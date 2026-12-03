FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      git build-essential ca-certificates curl nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 agent \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin agent \
    && mkdir -p /workspace /tmp/agent \
    && chown -R 10001:10001 /workspace /home/agent /tmp/agent

WORKDIR /workspace
USER 10001:10001
ENTRYPOINT []
CMD ["python", "--version"]
