# Test fixtures

What `FakeRunner` (in `tests/conftest.py`) answers with: one file per RPC call, per OMV major, in `omv7/` and
`omv8/`. Tests never contact a NAS.

- `<Service>.<method>.json` is the call's result. Every file has a `_source` key saying where it came from (the
  loader strips it). A result that is not a JSON object (`null`, a string, a list) goes under `_result`:
  `{"_source": "...", "_result": null}`. Otherwise the rest of the object is the result.
- `<Service>.<method>.error.json` is what `omv-rpc` prints on stderr when the call fails,
  `{"_source": "...", "response": null, "error": {"code": N, "message": "...", "trace": "..."}}`, and is raised
  through the same parser the real runner uses.
- A call with neither file, and no answer scripted in the test, fails the test and names the file to add.

Fixtures are hand-built from the OpenMediaVault source until a hardware run replaces them; `_source` says which.

## Index

One row per file, one file per line, so parallel branches each add their own rows. `test_runner.py` checks this
list against the files.

| Fixture | Source |
| ------- | ------ |
| `omv7/System.noop.json` | hand-built, OMV 7.7.24 source |
| `omv8/System.noop.json` | hand-built, OMV 8.8.1 source |
