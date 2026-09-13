"""Resolve and decode three public YouTube tracks without logging signed URLs."""

import subprocess

from utils.extractor_worker import audio, search


QUERIES = (
    "Rick Astley Never Gonna Give You Up official",
    "Daft Punk Get Lucky official audio",
    "The Weeknd Blinding Lights official audio",
)


def main() -> None:
    for index, query in enumerate(QUERIES, start=1):
        result = search(query, 1)
        if len(result["tracks"]) != 1:
            raise RuntimeError(f"Control track {index} could not be resolved")
        track = result["tracks"][0]
        stream = audio(track["url"])
        headers = stream.get("http_headers") or {}
        header_blob = "".join(
            f"{name}: {str(value).replace(chr(13), '').replace(chr(10), '')}\r\n"
            for name, value in headers.items()
            if name.replace("-", "").isalnum()
        )
        command = ["ffmpeg", "-nostdin", "-v", "error"]
        if header_blob:
            command.extend(["-headers", header_blob])
        command.extend(
            ["-i", stream["audio_url"], "-t", "30", "-vn", "-f", "null", "-"]
        )
        subprocess.run(command, check=True, timeout=50)
        print(f"track={index} title={track['title']!r} decoded_seconds=30 status=ok")


if __name__ == "__main__":
    main()
