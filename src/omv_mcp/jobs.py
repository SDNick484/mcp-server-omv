"""Background jobs on the NAS, followed by this server. Task 8 of docs/plans/v1.md.

OMV runs some RPCs in the background (section 3): the starting call answers at once with the path of a status
file, ``/tmp/bgstatus...``, and the job's output and end are read through that file. This module starts such a job,
keeps the status filename to itself, and follows the job with one task per job (``tasks.spawn_task``) until it
ends. Tools see only a job id minted here; the filename never leaves the server.

How a job is followed, and why:

- Only ``Exec.getOutput {filename, pos}`` is polled, with ``pos`` growing by what was read. ``Exec.isRunning`` is
  never called: both it and ``getOutput`` delete the status file once the job has ended (ASSUMPTION O-EXEC-DELETES),
  so a second reader would lose the output. The policy refuses ``isRunning`` from every origin as well.
- ``getOutput`` answers ``{filename, pos, output, running}`` (ASSUMPTION O-EXEC-OUTPUT). ``running`` false means the
  job ended well; a job that failed makes ``getOutput`` raise an RPC error instead. Either way that was the last
  read: the file is gone.
- The output is NAS-controlled text. It is kept as lines (control characters dropped, each line capped, the last
  ``MAX_LINES`` kept) and is returned only in a job's ``lines``, never in ``detail``, which is always this server's
  own words.
- ``Exec.stop {filename}`` sends the job SIGTERM (ASSUMPTION O-EXEC-STOP); the follower is then stopped with
  ``tasks.stop_task``, and one last read picks up what the job printed on its way out. Once SIGTERM is sent the job
  ends as ``stopped`` however the stop ends, a cancelled ``omv_stop_job`` included, so it never stays ``running``
  with no follower, holding its slot. A follower cancelled while its job is being stopped records that end too; one
  cancelled by shutdown while nothing was stopping its job leaves the job as it was.
- At most ``MAX_RUNNING`` jobs run at once, and one per kind and target. Jobs live in memory: after a restart an
  old id answers ``lost``. On shutdown the lifespan (``app.py``) stops every follower through
  ``tasks.stop_background_tasks``; the jobs themselves keep running on the NAS.

``run_job`` is the entry point for other modules (Task 6 runs ``Config.applyChangesBg`` through it with the
``CHANGES`` origin); the follower always polls with the ``JOBS`` origin, which is what the policy grants ``Exec``
calls to. ``Job.wait(timeout)`` (or ``wait_job``) waits for the end.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any, Literal, NotRequired, TypedDict

from . import app
from .client import OmvClient
from .errors import OmvError, OmvRpcError, OmvTransportError
from .policy import BG_FILENAME, Origin
from .tasks import spawn_task, stop_task

log = logging.getLogger(__name__)

__all__ = [
    "JOB_ID",
    "MAX_LINES",
    "MAX_RUNNING",
    "Job",
    "JobInfo",
    "JobState",
    "JobTable",
    "get_job",
    "get_table",
    "list_jobs",
    "run_job",
    "stop_job",
    "wait_job",
]

JobState = Literal["running", "succeeded", "failed", "stopped", "lost"]

MAX_RUNNING = 4  # jobs running at once, of every kind
MAX_LINES = 200  # output lines kept per job: the last ones
MAX_LINE_CHARS = 500  # a longer line is cut, with "..." at the end
MAX_KEPT = 32  # jobs remembered, running or ended; the oldest ended ones are forgotten first
POLL_INTERVAL = 2.0  # seconds between two Exec.getOutput calls
TRANSPORT_RETRIES = 3  # SSH failures in a row before a job is given up as lost
MAX_FOLLOW = 4 * 3600.0  # seconds a job is followed before it is given up as lost
STOP_TIMEOUT = 5.0  # seconds omv_stop_job waits for the follower to wind down
STOPPED = "Stopped by omv_stop_job: the job was sent SIGTERM. Its last output is in lines."

JOB_ID = re.compile(r"job-[0-9a-f]{8}", re.ASCII)

# Control characters other than tab, including ANSI escape sequences (apt colours its output).
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[@-Z\\-_]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class JobInfo(TypedDict):
    """One job as the tools report it. ``lines`` is the job's own output; ``detail`` is this server's words."""

    job: str  # the id this server minted, such as "job-1a2b3c4d"
    kind: str  # refresh_updates, smart_test, or what another module named it (apply_changes)
    target: str | None  # what it runs on, for kinds that have one (the disk and test of a SMART test)
    state: JobState
    started_at: str | None  # ISO 8601, UTC; None for an id this server does not know
    finished_at: str | None  # when this server saw it end; None while running
    detail: str  # what the state means, in this server's words, one or two sentences
    lines: NotRequired[list[str]]  # the last output lines (at most 200), as the NAS printed them


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(when: datetime | None) -> str | None:
    return when.isoformat(timespec="seconds") if when is not None else None


def clean_line(text: str) -> str:
    """One output line made safe to show: escapes and control characters dropped, a carriage-return overwrite kept
    as its last version (progress bars), and the length capped."""
    if "\r" in text:
        parts = [p for p in text.split("\r") if p.strip()]
        text = parts[-1] if parts else ""
    text = _CONTROL.sub("", _ANSI.sub("", text)).rstrip()
    if len(text) > MAX_LINE_CHARS:
        text = text[: MAX_LINE_CHARS - 3] + "..."
    return text


class Job:
    """One background job and its follower. Created by ``JobTable.start``; read through ``info()``."""

    def __init__(self, job_id: str, kind: str, target: str | None, filename: str) -> None:
        self.id = job_id
        self.kind = kind
        self.target = target
        self._filename = filename  # never returned to a tool
        self.state: JobState = "running"
        self.started_at = _now()
        self.finished_at: datetime | None = None
        self._why = ""  # this server's sentence for how it ended
        self._lines: deque[str] = deque(maxlen=MAX_LINES)
        self._partial = ""  # output after the last newline, waiting for the rest of its line
        self._pos = 0
        self._stopping = False
        self._ended = asyncio.Event()
        self.task: asyncio.Task[None] | None = None

    # --- what callers read ---------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.state == "running"

    @property
    def lines(self) -> list[str]:
        """The output kept so far, including a last line that has no newline yet."""
        lines = list(self._lines)
        if self._partial:
            lines = [*lines, clean_line(self._partial)][-MAX_LINES:]
        return lines

    def info(self, *, with_lines: bool = True) -> JobInfo:
        result: JobInfo = {
            "job": self.id,
            "kind": self.kind,
            "target": self.target,
            "state": self.state,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "detail": self.detail,
        }
        if with_lines:
            result["lines"] = self.lines
        return result

    @property
    def detail(self) -> str:
        if self.state == "running":
            if self._stopping:
                return "Stopping: the job was sent SIGTERM."
            return "Still running on the NAS. Ask again with omv_get_job for the output so far."
        return self._why

    async def wait(self, timeout: float | None = None) -> bool:
        """Wait until the job has ended, for at most ``timeout`` seconds. True when it has ended."""
        if self._ended.is_set():
            return True
        try:
            await asyncio.wait_for(self._ended.wait(), timeout)
        except TimeoutError:
            return False
        return True

    # --- what the follower and the table do ----------------------------------------------------
    def _add_output(self, text: str) -> None:
        text = self._partial + text
        *complete, self._partial = text.split("\n")
        for line in complete:
            self._lines.append(clean_line(line))
        if len(self._partial) > 16 * MAX_LINE_CHARS:  # a "line" that never ends: keep it bounded
            self._lines.append(clean_line(self._partial))
            self._partial = ""

    def _flush(self) -> None:
        """Keep a last line that never got its newline."""
        if self._partial:
            self._lines.append(clean_line(self._partial))
            self._partial = ""

    def _end(self, state: JobState, why: str) -> None:
        if not self.running:
            return
        self._flush()
        self.state = state
        self._why = why
        self.finished_at = _now()
        self._ended.set()


class JobTable:
    """This server run's jobs. One per ``OmvClient`` (``get_table``), so a restart starts with none."""

    def __init__(self, client: OmvClient) -> None:
        self.client = client
        self._jobs: dict[str, Job] = {}
        self._starting = asyncio.Lock()  # the limit check and the starting call happen together

    def __iter__(self) -> Iterator[Job]:
        return iter(list(self._jobs.values()))

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def running(self) -> list[Job]:
        return [job for job in self._jobs.values() if job.running]

    def refuse_if_full(self, kind: str, target: str | None) -> None:
        """Raise ``OmvError`` when one more job of this kind and target would break a limit."""
        for job in self.running():
            if job.kind == kind and job.target == target:
                on = f" on {target}" if target else ""
                raise OmvError(
                    f"A {kind} job{on} is already running ({job.id}); follow it with omv_get_job or stop it with "
                    "omv_stop_job before starting another."
                )
        if len(self.running()) >= MAX_RUNNING:
            raise OmvError(
                f"{MAX_RUNNING} jobs are already running, the most this server follows at once; wait for one to end "
                "(omv_get_job) or stop one (omv_stop_job)."
            )

    async def start(
        self,
        kind: str,
        service: str,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        origin: Origin = Origin.JOBS,
        target: str | None = None,
    ) -> Job:
        """Make the starting call with ``origin`` and follow the job it starts. Raises ``OmvError`` for a limit,
        a policy refusal, or a failed starting call; nothing is followed then."""
        async with self._starting:
            self.refuse_if_full(kind, target)
            filename = await self.client.call(service, method, params, origin=origin)
            # ASSUMPTION O-BG-FILENAME: a background RPC answers with the bare path of its status file.
            if not isinstance(filename, str) or not BG_FILENAME.fullmatch(filename):
                raise OmvError(
                    f"OMV answered {service}.{method} with something that is not a background job's status file, so "
                    "this server cannot follow it; the job may have started anyway."
                )
            job = Job(self._new_id(), kind, target, filename)
            self._jobs[job.id] = job
            self._forget_old()
            job.task = spawn_task(self._follow(job), name=f"omv job {job.id} ({kind})", on_error=self._on_error(job))
            log.info("started %s job %s (%s.%s)", kind, job.id, service, method)
            return job

    async def stop(self, job: Job) -> None:
        """Send the job SIGTERM, stop its follower, and read what it printed on its way out."""
        if not job.running:
            return
        job._stopping = True
        try:
            # ASSUMPTION O-EXEC-STOP: Exec.stop {filename} sends the job SIGTERM.
            await self.client.call("Exec", "stop", {"filename": job._filename}, origin=Origin.JOBS)
        except BaseException as exc:
            if isinstance(exc, OmvRpcError) and not job.running:
                return  # it ended on its own just before, and the status file was already gone
            job._stopping = False
            raise
        # SIGTERM is sent. From here the job ends as stopped however this call ends: a cancelled omv_stop_job (or any
        # error) between here and the last read must not leave it running with no follower, holding its slot.
        follower = job.task
        try:
            await stop_task(follower, STOP_TIMEOUT, f"job {job.id} follower")
            if not job.running and not (follower is not None and follower.cancelled()):
                return  # the follower saw it end before it was cancelled: the status file is gone, nothing to read
            try:
                # One last read: the rest of the output, and (if it has exited) OMV deletes the status file.
                last = await self.client.call(
                    "Exec", "getOutput", {"filename": job._filename, "pos": job._pos}, origin=Origin.JOBS
                )
                if isinstance(last, dict) and isinstance(last.get("output"), str):
                    job._add_output(last["output"])
                    job._flush()  # the follower may have recorded the end already, so _end below would not
            except OmvError as exc:
                log.debug("last read of stopped job %s failed: %s", job.id, exc)
        finally:
            # No await here: a cancelled caller would be interrupted again. A follower stop_task abandoned, or one this
            # call was cancelled before stopping, is cancelled once more; it ends on its own once the job has ended.
            if follower is not None and not follower.done():
                follower.cancel()
            job._end("stopped", STOPPED)

    # --- internals -----------------------------------------------------------------------------
    def _new_id(self) -> str:
        while True:
            job_id = f"job-{secrets.token_hex(4)}"
            if job_id not in self._jobs:
                return job_id

    def _forget_old(self) -> None:
        ended = [job_id for job_id, job in self._jobs.items() if not job.running]
        while len(self._jobs) > MAX_KEPT and ended:
            del self._jobs[ended.pop(0)]

    @staticmethod
    def _on_error(job: Job) -> Callable[[BaseException], None]:
        def handle(exc: BaseException) -> None:
            log.error("following job %s failed", job.id, exc_info=exc)
            job._end("lost", "This server stopped following the job after an internal error; it may still be running.")

        return handle

    async def _follow(self, job: Job) -> None:
        """Follow one job until it ends (``_poll``). Cancellation comes from omv_stop_job (``stop_task``) or from
        shutdown (``stop_background_tasks``) and is never swallowed. A job being stopped is ended as stopped first, so
        it cannot stay running with no follower even if the stop that cancelled this is itself cancelled; omv_stop_job
        still makes its last read afterwards. Any other job is left as it is: shutdown leaves it running on the NAS."""
        try:
            await self._poll(job)
        except asyncio.CancelledError:
            if job._stopping:
                job._end("stopped", STOPPED)
            raise

    async def _poll(self, job: Job) -> None:
        """Poll ``Exec.getOutput`` until the job ends. Records the end state; never raises for an OMV answer."""
        loop = asyncio.get_running_loop()
        give_up_at = loop.time() + MAX_FOLLOW
        failures = 0
        # Cancellation is not caught here: it ends the loop, and _follow decides what it means for the job.
        while job.running:
            try:
                answer = await self.client.call(
                    "Exec", "getOutput", {"filename": job._filename, "pos": job._pos}, origin=Origin.JOBS
                )
            except OmvRpcError as exc:
                # ASSUMPTION O-EXEC-OUTPUT: a job that failed surfaces as an RPC error from getOutput.
                # Any error ends the job here, whatever its code (OMV 8 sends 0 for all of them, O-404-MISSING), and
                # none is read as "not found": a status file that is already gone ("Failed to open file ... mode=r")
                # is about the job, not a missing Exec service. That message names the file, which never leaves the
                # server, so it is replaced in the line kept.
                job._flush()
                job._lines.append(clean_line(str(exc).replace(job._filename, "<status file>")))
                if job._stopping:
                    job._end("stopped", "Stopped by omv_stop_job: the job was sent SIGTERM.")
                else:
                    job._end(
                        "failed",
                        f"The job failed: OMV answered error {exc.code} when its output was read. The last lines "
                        "say why.",
                    )
                return
            except OmvTransportError:
                failures += 1
                if failures >= TRANSPORT_RETRIES:
                    job._end(
                        "lost",
                        f"The NAS stopped answering ({failures} failed reads in a row), so this server stopped "
                        "following the job; it may still be running there.",
                    )
                    return
            else:
                failures = 0
                if not self._take(job, answer):
                    return
            if loop.time() >= give_up_at:
                job._end(
                    "lost",
                    f"This server stopped following the job after {MAX_FOLLOW / 3600:.0f} hours; it may still be "
                    "running on the NAS.",
                )
                return
            await asyncio.sleep(POLL_INTERVAL)

    @staticmethod
    def _take(job: Job, answer: Any) -> bool:
        """Record one ``getOutput`` answer. False when the job has ended (or the answer cannot be read)."""
        output = answer.get("output") if isinstance(answer, dict) else None
        running = answer.get("running") if isinstance(answer, dict) else None
        if not isinstance(output, str) or not isinstance(running, bool):
            job._end(
                "lost",
                "OMV answered Exec.getOutput with something this server cannot read, so it stopped following the "
                "job; it may still be running on the NAS.",
            )
            return False
        job._add_output(output)
        pos = answer.get("pos")
        if isinstance(pos, int) and not isinstance(pos, bool) and pos >= job._pos:
            job._pos = pos
        else:
            job._pos += len(output.encode("utf-8"))
        if running:
            return True
        if job._stopping:
            job._end("stopped", STOPPED)
        else:
            job._end("succeeded", "The job finished without an error.")
        return False


_table: JobTable | None = None


def get_table() -> JobTable:
    """This server run's job table, bound to ``app.get_client()``. A new run (a new client) gets a new, empty one."""
    global _table
    client = app.get_client()
    if _table is None or _table.client is not client:
        _table = JobTable(client)
    return _table


async def run_job(
    kind_label: str,
    service: str,
    method: str,
    params: Mapping[str, Any] | None = None,
    *,
    origin: Origin = Origin.JOBS,
    target: str | None = None,
) -> Job:
    """Start a background RPC and follow it as a job; for tool modules (Task 6 runs apply this way).

    ``origin`` is the policy origin of the starting call only (``Origin.CHANGES`` for ``Config.applyChangesBg``);
    the follower always reads with ``Origin.JOBS``. The limits apply: one running job per ``kind_label`` and
    ``target``, and at most ``MAX_RUNNING`` in all. Dry run is the caller's to check: this sends the call.
    ``await job.wait(timeout)`` waits for the end; ``job.info()`` is what a tool returns.
    """
    return await get_table().start(kind_label, service, method, params, origin=origin, target=target)


def unknown_job(job_id: str) -> JobInfo:
    """What an id answers that this run never minted: lost, since jobs are kept in memory only."""
    return {
        "job": job_id,
        "kind": "unknown",
        "target": None,
        "state": "lost",
        "started_at": None,
        "finished_at": None,
        "detail": (
            "This server has no job with that id. Jobs are kept in memory, so one started before the server "
            "restarted is lost; whatever it was doing on the NAS went on without it."
        ),
    }


def check_id(job_id: str) -> str:
    if not JOB_ID.fullmatch(job_id):
        raise OmvError("That is not a job id; ids look like job-1a2b3c4d, and omv_get_job without one lists them.")
    return job_id


def get_job(job_id: str) -> JobInfo:
    job = get_table().get(check_id(job_id))
    return job.info() if job is not None else unknown_job(job_id)


def list_jobs() -> list[JobInfo]:
    """This run's jobs, newest first, without their output."""
    return [job.info(with_lines=False) for job in reversed(list(get_table()))]


async def stop_job(job_id: str) -> JobInfo:
    table = get_table()
    job = table.get(check_id(job_id))
    if job is None:
        return unknown_job(job_id)
    await table.stop(job)
    return job.info()


async def wait_job(job: Job, timeout: float) -> JobInfo:
    """Wait for ``job`` to end, for at most ``timeout`` seconds, and return it as it is then (``running`` when the
    time ran out; the job goes on and is still followed)."""
    await job.wait(timeout)
    return job.info()
