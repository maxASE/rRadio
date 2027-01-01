FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Liquidsoap only reads the downloaded files, so a plain unprivileged user is enough.
RUN useradd --uid 10000 --create-home radio && mkdir -p /data && chown radio /data
USER radio
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"

# X-Forwarded-For/-Proto are believed only from a reverse proxy on the same machine or the
# local network (nginx, Nginx Proxy Manager, Traefik in Docker). Trusting everyone let any
# client pick its own address and so dodge the limit on wrong passwords.
ENV FORWARDED_ALLOW_IPS="127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fd00::/8"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--proxy-headers"]
