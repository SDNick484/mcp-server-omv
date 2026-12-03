# Optional: the MCP server as a non-root container. The primary deploy is deploy/alpine/ (OpenRC).
#   docker build -f deploy/docker/Dockerfile -t mcp-server-omv .
#   docker run --rm -v omv-data:/data --entrypoint ssh-keygen mcp-server-omv \
#     -t ed25519 -N '' -C mcp-server-omv -f /data/id_ed25519                          # once: the SSH key
#   docker run --rm -v omv-data:/data -e OMV_HOST=<nas host> mcp-server-omv check     # once: trust the NAS's host key
#   docker run -d --name omv -p 127.0.0.1:8710:8710 -v omv-data:/data -e OMV_HOST=<nas host> \
#     -e MCP_HTTP_BIND=0.0.0.0 -e CF_ACCESS_TEAM_DOMAIN=... -e CF_ACCESS_AUD=... mcp-server-omv
# Binding 0.0.0.0 inside the container requires the Cloudflare Access settings (remote.py refuses otherwise).
# The server runs the system `ssh`, so the image carries openssh-client. The container needs outbound TCP to
# the NAS's SSH port (22 unless OMV_SSH_PORT says otherwise); nothing is discovered, so no --network host.
FROM python:3.12-alpine AS builder
RUN apk add --no-cache build-base linux-headers
WORKDIR /build
COPY . .
RUN pip wheel --no-cache-dir --wheel-dir=/wheels .

FROM python:3.12-alpine
RUN apk add --no-cache openssh-client \
    && addgroup -S mcp && adduser -S -G mcp -u 10001 mcp \
    && mkdir /data && chown mcp:mcp /data
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels
USER 10001
WORKDIR /home/mcp
# Everything the server keeps lives in /data: config.json (OMV_CONFIG_DIR), the SSH private key, and the
# known_hosts file ssh fills in on first contact (accept-new). ssh refuses a key that others can read.
ENV OMV_CONFIG_DIR=/data \
    OMV_SSH_KEY=/data/id_ed25519 \
    OMV_SSH_KNOWN_HOSTS=/data/known_hosts
VOLUME /data
EXPOSE 8710
# 200 unless the NAS is known to be unreachable (503); an unconfigured server answers 200.
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8710/healthz || exit 1
ENTRYPOINT ["mcp-server-omv"]
CMD ["serve", "--http"]
