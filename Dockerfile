FROM mwader/static-ffmpeg:7.1 AS ffmpeg
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1

# Устанавливаем системную библиотеку Opus для голоса Discord
RUN apt-get update && apt-get install -y --no-install-recommends libopus0 && rm -rf /var/lib/apt/lists/*

# Копируем ffmpeg
COPY --from=ffmpeg /ffmpeg /usr/local/bin/
COPY --from=ffmpeg /ffprobe /usr/local/bin/

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["python", "bot.py"]
