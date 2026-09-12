import json
import time
from pathlib import Path

from config import HEARTBEAT_FILE, HEARTBEAT_MAX_AGE_SECONDS


def main() -> None:
    try:
        heartbeat = json.loads(Path(HEARTBEAT_FILE).read_text(encoding="utf-8"))
        healthy = (
            bool(heartbeat.get("ready"))
            and time.time() - float(heartbeat["timestamp"]) <= HEARTBEAT_MAX_AGE_SECONDS
        )
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        healthy = False
    raise SystemExit(0 if healthy else 1)


if __name__ == "__main__":
    main()
