# Ucron: cron jobs of a UGREEN NAS in a web interface. amd64 and arm64.
# Only the Python standard library; tzdata for the NAS's time zone,
# openssl for the self-signed certificate.
FROM python:3.12-slim-trixie

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends openssl tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip

COPY app /app
COPY LICENSE /app/LICENSE
RUN chmod -R a+rX /app && python -m compileall -q /app && mkdir -p /config

ENV LANG=C.UTF-8 PYTHONUNBUFFERED=1 UCRON_CONFIG=/config \
    UCRON_SPOOL=/host/spool UCRON_PASSWD=/host/etc/passwd \
    UCRON_SYSTEM_CRONTAB=/host/etc/crontab UCRON_CRON_D=/host/etc/cron.d \
    UCRON_CRON_LOG=/host/log/cron.log
VOLUME /config
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s CMD ["python", "-c", \
    "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % (os.environ.get('UCRON_PORT') or 8080), timeout=4)"]
# Runs as root inside the container: the crontabs belong to their users and
# must be written with that owner. What root may do here is cut down to two
# capabilities in docker-compose.yml.
CMD ["python", "/app/server.py"]
