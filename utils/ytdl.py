import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass
from typing import Any

from config import (
    EXTRACT_CONCURRENCY,
    EXTRACT_WAITERS,
    MAX_PLAYLIST_TRACKS,
    PLAYLIST_EXTRACT_TIMEOUT,
    TRACK_EXTRACT_TIMEOUT,
)

logger = logging.getLogger(__name__)


class ExtractionError(RuntimeError):
    pass


class ExtractionBusyError(ExtractionError):
    pass


@dataclass
class Track:
    title: str
    url: str
    duration: float
    requester: Any
    thumbnail: str | None = None
    audio_url: str | None = None
    http_headers: dict[str, str] | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any], requester: Any) -> "Track":
        url = payload.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ExtractionError("Extractor returned an invalid track URL")
        return cls(
            title=str(payload.get("title") or "Unknown Track")[:500],
            url=url,
            duration=float(payload.get("duration") or 0),
            requester=requester,
            thumbnail=payload.get("thumbnail"),
        )


class ExtractorPool:
    """Run yt-dlp in killable child processes with a bounded global queue."""

    def __init__(self) -> None:
        self._semaphore = asyncio.Semaphore(EXTRACT_CONCURRENCY)
        self._counter_lock = asyncio.Lock()
        self._outstanding = 0

    @property
    def outstanding(self) -> int:
        return self._outstanding

    async def _reserve(self) -> None:
        async with self._counter_lock:
            if self._outstanding >= EXTRACT_CONCURRENCY + EXTRACT_WAITERS:
                raise ExtractionBusyError(
                    "The extractor queue is busy. Try again in a moment."
                )
            self._outstanding += 1

    async def _release(self) -> None:
        async with self._counter_lock:
            self._outstanding -= 1

    async def run(self, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
        await self._reserve()
        try:
            async with self._semaphore:
                return await self._run_process(payload, timeout)
        finally:
            await self._release()

    async def _run_process(
        self, payload: dict[str, Any], timeout: int
    ) -> dict[str, Any]:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "utils.extractor_worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=os.getcwd(),
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(json.dumps(payload).encode("utf-8")),
                timeout=timeout,
            )
        except asyncio.TimeoutError as exc:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise ExtractionError(
                f"Extractor timed out after {timeout} seconds"
            ) from exc
        except asyncio.CancelledError:
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise

        diagnostics = stderr.decode("utf-8", errors="replace").strip()
        if diagnostics:
            logger.warning("extractor_diagnostics message=%r", diagnostics[-2000:])
        try:
            result = json.loads(stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExtractionError("Extractor returned an invalid response") from exc
        if process.returncode or not result.get("ok"):
            raise ExtractionError(str(result.get("error") or "Extractor failed"))
        return result

    async def extract_music(
        self, query: str, requester: Any
    ) -> tuple[list[Track], str | None, bool]:
        is_playlist = query.startswith(("http://", "https://")) and (
            "list=" in query or "playlist" in query
        )
        result = await self.run(
            {"action": "search", "query": query, "max_tracks": MAX_PLAYLIST_TRACKS},
            PLAYLIST_EXTRACT_TIMEOUT if is_playlist else TRACK_EXTRACT_TIMEOUT,
        )
        tracks = [
            Track.from_payload(item, requester) for item in result.get("tracks", [])
        ]
        return tracks, result.get("playlist_title"), bool(result.get("truncated"))

    async def get_audio_info(self, video_url: str) -> dict[str, Any]:
        result = await self.run(
            {"action": "audio", "url": video_url}, TRACK_EXTRACT_TIMEOUT
        )
        audio_url = result.get("audio_url")
        if not isinstance(audio_url, str) or not audio_url.startswith(
            ("http://", "https://")
        ):
            raise ExtractionError("Extractor returned no playable audio URL")
        headers = result.get("http_headers")
        return {
            "audio_url": audio_url,
            "http_headers": headers if isinstance(headers, dict) else {},
            "duration": float(result.get("duration") or 0),
        }


def format_duration(seconds: float) -> str:
    if not seconds:
        return "00:00"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
