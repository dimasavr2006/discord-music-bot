# Деплой и откат через Git

Рабочая ветка: `codex/music-bot-stability`. Файл `.env` хранится только на сервере, игнорируется Git и не попадает в образ.

## Деплой выбранного коммита

```sh
cd /root/music_bot
git fetch origin
git checkout codex/music-bot-stability
git pull --ff-only
git checkout <commit-sha>
docker compose build bot
docker compose up -d --no-deps --force-recreate bot
docker inspect discord-music-bot --format '{{.State.Health.Status}} {{.RestartCount}}'
```

После проверки релиза ветку можно вернуть командой `git checkout codex/music-bot-stability`. Запущенный контейнер от этого не меняется.

## Откат

```sh
cd /root/music_bot
git checkout <previous-good-commit-sha>
docker compose build bot
docker compose up -d --no-deps --force-recreate bot
docker inspect discord-music-bot --format '{{.State.Health.Status}} {{.RestartCount}}'
```

Отдельные Docker-теги для отката не создаются. Docker-образ остаётся обычным результатом сборки выбранного Git-коммита.
