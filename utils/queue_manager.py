import asyncio
import time
import uuid
from typing import Any

from utils.ytdl import Track


class QueueManager:
    VALID_STATES = {"idle", "preparing", "playing", "paused", "closing"}

    def __init__(self, voice_client: Any = None):
        self.queue: list[Track] = []
        self.current: Track | None = None
        self.loop_mode = "off"
        self.volume = 1.0
        self.voice_client = voice_client
        self.text_channel: Any = None
        self.state = "idle"
        self.session_id = uuid.uuid4().hex
        self.attempt_id = 0
        self.retry_count = 0
        self.control_reason: str | None = None
        self.closed = False
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.worker_task: asyncio.Task | None = None
        self.prepare_task: asyncio.Task | None = None
        self.idle_task: asyncio.Task | None = None
        self.finish_future: asyncio.Future | None = None
        self.started_at: float | None = None
        self.paused_at: float | None = None
        self.paused_total = 0.0

    def add_many(self, tracks: list[Track], limit: int) -> list[Track]:
        accepted = tracks[: max(0, limit - len(self.queue))]
        self.queue.extend(accepted)
        if accepted:
            self.wake.set()
        return accepted

    def remove(self, index: int) -> Track | None:
        if 0 <= index < len(self.queue):
            return self.queue.pop(index)
        return None

    def shuffle(self) -> None:
        import random

        random.shuffle(self.queue)

    def select_next(self) -> Track | None:
        if self.current is not None:
            return self.current
        if self.queue:
            self.current = self.queue.pop(0)
            self.retry_count = 0
        return self.current

    def finish_current(self, reason: str, failed: bool = False) -> None:
        track = self.current
        if track is None:
            return
        if not failed and reason == "natural" and self.loop_mode == "track":
            self.retry_count = 0
            return
        if not failed and reason == "natural" and self.loop_mode == "queue":
            self.queue.append(track)
        self.current = None
        self.retry_count = 0

    def skip_to(self, index: int) -> Track | None:
        if not 0 <= index < len(self.queue):
            return None
        target = self.queue[index]
        if self.loop_mode == "queue":
            skipped = self.queue[:index]
            tail = [self.current] if self.current is not None else []
            self.queue = self.queue[index:] + tail + skipped
        else:
            self.queue = self.queue[index:]
        return target

    def set_loop(self, mode: str) -> bool:
        if mode not in {"off", "track", "queue"}:
            return False
        self.loop_mode = mode
        return True

    def begin_attempt(self) -> int:
        self.attempt_id += 1
        self.state = "preparing"
        self.started_at = None
        self.paused_at = None
        self.paused_total = 0.0
        return self.attempt_id

    def begin_playing(self) -> None:
        self.state = "playing"
        self.started_at = time.monotonic()
        self.paused_at = None
        self.paused_total = 0.0

    def pause_clock(self) -> None:
        if self.state == "playing":
            self.state = "paused"
            self.paused_at = time.monotonic()

    def resume_clock(self) -> None:
        if self.state == "paused":
            if self.paused_at is not None:
                self.paused_total += time.monotonic() - self.paused_at
            self.paused_at = None
            self.state = "playing"

    def elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        end = self.paused_at if self.paused_at is not None else time.monotonic()
        return max(0.0, end - self.started_at - self.paused_total)

    def invalidate(self) -> None:
        self.closed = True
        self.state = "closing"
        self.session_id = uuid.uuid4().hex
        self.control_reason = "stop"
        self.wake.set()
