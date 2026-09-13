import subprocess

import yt_dlp


URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
CLIENTS = (None, "web", "web_safari", "mweb", "android", "ios", "tv")


def probe(client):
    options = {"format": "bestaudio/best", "quiet": True, "no_warnings": True}
    if client:
        options["extractor_args"] = {"youtube": {"player_client": [client]}}
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(URL, download=False)
    headers = info.get("http_headers") or {}
    header_blob = "".join(
        f"{name}: {str(value).replace(chr(13), '').replace(chr(10), '')}\r\n"
        for name, value in headers.items()
        if name.replace("-", "").isalnum()
    )
    command = ["ffmpeg", "-nostdin", "-v", "error"]
    if header_blob:
        command.extend(["-headers", header_blob])
    command.extend(["-i", info["url"], "-t", "5", "-vn", "-f", "null", "-"])
    subprocess.run(command, check=True, timeout=20)


for candidate in CLIENTS:
    try:
        probe(candidate)
        print(f"client={candidate or 'default'} status=ok")
    except Exception as exc:
        print(
            f"client={candidate or 'default'} status=failed error={type(exc).__name__}"
        )
