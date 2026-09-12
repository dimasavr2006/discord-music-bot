import yt_dlp

YDL_OPTS = {
    'format': 'bestaudio/best',
    'quiet': True,
    'no_warnings': True,
    'default_search': 'ytsearch',
    'nocheckcertificate': True,
    'ignoreerrors': True,
    'logtostderr': False,
    'extractor_args': {
        'youtube': {
            'player_client': ['android', 'ios', 'mweb', 'web']
        }
    }
}

class Track:
    def __init__(self, title, url, duration, requester, thumbnail=None, audio_url=None, http_headers=None):
        self.title = title
        self.url = url
        self.duration = duration
        self.requester = requester
        self.thumbnail = thumbnail
        self.audio_url = audio_url
        self.http_headers = http_headers or {}

def normalize_url(entry):
    if not entry:
        return None
    url = entry.get('webpage_url') or entry.get('url')
    entry_id = entry.get('id')

    if url and (url.startswith('http://') or url.startswith('https://')):
        return url
    elif entry_id:
        return f"https://www.youtube.com/watch?v={entry_id}"
    elif url:
        return f"https://www.youtube.com/watch?v={url}"
    return None

def extract_music(query: str, requester):
    is_url = query.startswith('http://') or query.startswith('https://')

    opts = {
        **YDL_OPTS,
        'extract_flat': True if (is_url and ('list=' in query or 'playlist' in query)) else False
    }

    search_target = query if is_url else f"ytsearch1:{query}"

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(search_target, download=False)
        if not info:
            return [], None

        if 'entries' in info and not is_url:
            entries = [e for e in info['entries'] if e]
            if not entries:
                return [], None
            e = entries[0]
            video_url = normalize_url(e) or query
            track = Track(
                title=e.get('title', 'Unknown Track'),
                url=video_url,
                duration=e.get('duration', 0) or 0,
                requester=requester,
                thumbnail=e.get('thumbnail')
            )
            return [track], None

        if info.get('_type') == 'playlist' or ('entries' in info and is_url):
            playlist_title = info.get('title', 'Playlist')
            raw_entries = info.get('entries', [])
            tracks = []
            for e in raw_entries:
                if not e:
                    continue
                video_url = normalize_url(e)
                if not video_url:
                    continue
                t = Track(
                    title=e.get('title', 'Unknown Track'),
                    url=video_url,
                    duration=e.get('duration', 0) or 0,
                    requester=requester,
                    thumbnail=e.get('thumbnail')
                )
                tracks.append(t)
            return tracks, playlist_title

        video_url = normalize_url(info) or (query if is_url else search_target)
        track = Track(
            title=info.get('title', 'Unknown Track'),
            url=video_url,
            duration=info.get('duration', 0) or 0,
            requester=requester,
            thumbnail=info.get('thumbnail')
        )
        return [track], None

def get_audio_info(video_url: str):
    opts = {
        **YDL_OPTS,
        'extract_flat': False
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(video_url, download=False)
        if 'entries' in info and info['entries']:
            info = info['entries'][0]

        audio_url = info.get('url')
        http_headers = info.get('http_headers', {})

        if not audio_url and 'requested_formats' in info:
            for fmt in info['requested_formats']:
                if fmt.get('acodec') != 'none':
                    audio_url = fmt.get('url')
                    http_headers = fmt.get('http_headers', http_headers)
                    break
        if not audio_url and 'formats' in info:
            for fmt in reversed(info['formats']):
                if fmt.get('acodec') != 'none' and fmt.get('url'):
                    audio_url = fmt.get('url')
                    http_headers = fmt.get('http_headers', http_headers)
                    break

        return {
            'audio_url': audio_url,
            'http_headers': http_headers,
            'title': info.get('title', 'Unknown'),
            'duration': info.get('duration', 0),
            'thumbnail': info.get('thumbnail'),
            'url': video_url
        }

def format_duration(seconds):
    if not seconds:
        return "00:00"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
