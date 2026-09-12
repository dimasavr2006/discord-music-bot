FROM mwader/static-ffmpeg:7.1 AS ffmpeg
FROM denoland/deno:bin-2.9.6 AS deno
FROM python:3.11.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/home/musicbot/.local/bin:$PATH

RUN apt-get update \
    && apt-get install -y --no-install-recommends libopus0 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 musicbot \
    && useradd --uid 10001 --gid musicbot --create-home musicbot

COPY --from=ffmpeg /ffmpeg /usr/local/bin/ffmpeg
COPY --from=ffmpeg /ffprobe /usr/local/bin/ffprobe
COPY --from=deno /deno /usr/local/bin/deno

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=musicbot:musicbot bot.py config.py healthcheck.py ./
COPY --chown=musicbot:musicbot cogs ./cogs
COPY --chown=musicbot:musicbot utils ./utils

USER musicbot
HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=3 \
    CMD ["python", "healthcheck.py"]
CMD ["python", "bot.py"]
