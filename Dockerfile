FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# soundfile's wheel bundles libsndfile, so no system packages are needed.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src

RUN useradd --uid 1000 --no-create-home app && install -d -o app -g app /data
USER app
VOLUME /data

ENV SUNOCLEANSER_HOST=0.0.0.0 \
    SUNOCLEANSER_PORT=8080 \
    SUNOCLEANSER_DATA=/data \
    SUNOCLEANSER_SETTINGS=/data/settings.json
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --start-interval=1s \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['SUNOCLEANSER_PORT'] + '/healthz', timeout=4)"]

CMD ["python", "-m", "src.web"]
