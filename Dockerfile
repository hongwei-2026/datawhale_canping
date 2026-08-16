# accreditation-agent — Sealos / amd64 production image
# Base: DaoCloud mirror of python:3.11-slim-bookworm (Docker Hub often unreachable in CN)
FROM docker.m.daocloud.io/library/python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=src \
    HOST=0.0.0.0 \
    PORT=8767

WORKDIR /app

RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
      sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources; \
    fi; \
    if [ -f /etc/apt/sources.list ]; then \
      sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates; \
    rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src
COPY web-app ./web-app
COPY schema ./schema
COPY data ./data
COPY docs ./docs
COPY entrypoint.sh /app/entrypoint.sh

# Seed snapshot for first boot onto empty PVC (entrypoint copies if missing)
COPY storage ./storage-seed

RUN mkdir -p /app/storage /app/storage/course_packages /app/storage/reports \
    && chmod +x /app/entrypoint.sh \
    && pip install -i https://mirrors.aliyun.com/pypi/simple/ --no-cache-dir -e .

EXPOSE 8767

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8767/', timeout=3)" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
