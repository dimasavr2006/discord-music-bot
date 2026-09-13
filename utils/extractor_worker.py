"""JSON-in/JSON-out yt-dlp worker, intentionally launched as a subprocess."""

import json
import sys
import traceback
from typing import Any

import yt_dlp


BASE_OPTIONS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": False,
    "default_search": "ytsearch",
    "nocheckcertificate": True,
    "noplaylist": False,
}


def normalize_url(entry: dict[str, Any]) -> str | None:
    url = entry.get("webpage_url") or entry.get("original_url") or entry.get("url")
    entry_id = entry.get("id")
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return url
    if entry_id:
        return f"https://www.youtube.com/watch?v={entry_id}"
    return None


def track_payload(entry: dict[str, Any]) -> dict[str, Any] | None:
    url = normalize_url(entry)
    if not url:
        return None
    return {
        "title": entry.get("title") or "Unknown Track",
        "url": url,
        "duration": entry.get("duration") or 0,
        "thumbnail": entry.get("thumbnail"),
    }


def search(query: str, max_tracks: int) -> dict[str, Any]:
    is_url = query.startswith(("http://", "https://"))
    is_playlist = is_url and ("list=" in query or "playlist" in query)
    options = {
        **BASE_OPTIONS,
        "ignoreerrors": is_playlist,
        "extract_flat": "in_playlist" if is_playlist else False,
        "playlistend": max_tracks + 1 if is_playlist else None,
    }
    target = query if is_url else f"ytsearch1:{query}"
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(target, download=False)
    if not info:
        raise RuntimeError("No results were returned")
    entries = [item for item in (info.get("entries") or []) if item]
    if entries:
        selected = entries[:max_tracks] if is_playlist else entries[:1]
        tracks = [payload for item in selected if (payload := track_payload(item))]
        return {
            "ok": True,
            "tracks": tracks,
            "playlist_title": info.get("title") if is_playlist else None,
            "truncated": is_playlist and len(entries) > max_tracks,
        }
    payload = track_payload(info)
    if not payload:
        raise RuntimeError("Result did not contain a playable webpage URL")
    return {"ok": True, "tracks": [payload], "playlist_title": None, "truncated": False}


def audio(url: str) -> dict[str, Any]:
    errors = []
    for client in ("web_safari", "android"):
        try:
            return _audio_with_client(url, client)
        except Exception as exc:
            errors.append(f"{client}: {exc}")
    raise RuntimeError(
        "No verified YouTube client returned audio: " + "; ".join(errors)
    )


def _audio_with_client(url: str, client: str) -> dict[str, Any]:
    options = {
        **BASE_OPTIONS,
        "ignoreerrors": False,
        "extract_flat": False,
        # The default ANDROID_VR client returns HTTP 403 from this production IP.
        # web_safari works with EJS; android covers videos without Safari formats.
        "extractor_args": {"youtube": {"player_client": [client]}},
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        raise RuntimeError("No audio information was returned")
    entries = [item for item in (info.get("entries") or []) if item]
    if entries:
        info = entries[0]
    audio_url = info.get("url")
    headers = info.get("http_headers") or {}
    if not audio_url:
        formats = info.get("requested_formats") or info.get("formats") or []
        candidates = [f for f in formats if f.get("acodec") != "none" and f.get("url")]
        if candidates:
            chosen = candidates[-1]
            audio_url = chosen["url"]
            headers = chosen.get("http_headers") or headers
    if not audio_url:
        raise RuntimeError("No playable audio format was returned")
    return {
        "ok": True,
        "audio_url": audio_url,
        "http_headers": headers,
        "duration": info.get("duration") or 0,
    }


def main() -> None:
    try:
        request = json.load(sys.stdin)
        if request.get("action") == "search":
            result = search(str(request["query"]), int(request["max_tracks"]))
        elif request.get("action") == "audio":
            result = audio(str(request["url"]))
        else:
            raise ValueError("Unknown extractor action")
        print(json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        traceback.print_exc(file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
