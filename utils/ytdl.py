import yt_dlp

YDL_OPTS = {
    'format': 'bestaudio/best',
    'quiet': True,
    'no_warnings': True,
    'default_search': 'ytsearch',
    'extract_flat': False,
}

FFMPEG_OPTIONS = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
    'options': '-vn'
}

class Track:
    def __init__(self, title, url, duration, requester, thumbnail=None, audio_url=None):
        self.title = title
        self.url = url
        self.duration = duration
        self.requester = requester
        self.thumbnail = thumbnail
        self.audio_url = audio_url

def search_youtube(query: str, max_results: int = 5):
    opts = {**YDL_OPTS, 'default_search': 'ytsearch'}
    search_query = f"ytsearch{max_results}:{query}" if not query.startswith('http') else query
    
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(search_query, download=False)
        entries = info.get('entries', [info]) if 'entries' in info else [info]
        return entries

def get_audio_info(video_url: str):
    opts = {
        **YDL_OPTS,
        'format': 'bestaudio[ext=webm]/bestaudio/best',
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(video_url, download=False)
        return {
            'audio_url': info['url'],
            'title': info.get('title', 'Unknown'),
            'duration': info.get('duration', 0),
            'thumbnail': info.get('thumbnail'),
            'url': video_url
        }

def format_duration(seconds):
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
