import asyncio
import unittest
from types import SimpleNamespace as NS

from cogs.music import Music
from utils.queue_manager import QueueManager
from utils.ytdl import ExtractionError, Track


class FakeSource:
    def __init__(self):
        self.volume = 1.0
        self.cleaned = False

    def cleanup(self):
        self.cleaned = True


class FakeVoice:
    def __init__(self):
        self.playing = False
        self.paused = False
        self.connected = True
        self.starts = []
        self.source = None
        self.after = None
        self.disconnects = 0

    def play(self, source, after):
        if self.playing or self.paused:
            raise RuntimeError("Already playing audio")
        self.playing = True
        self.source = source
        self.starts.append(source.track_title)
        self.after = after

    def finish(self, error=None):
        callback = self.after
        self.after = None
        self.playing = False
        self.paused = False
        if callback:
            callback(error)

    def stop(self):
        self.finish()

    def pause(self):
        self.playing = False
        self.paused = True

    def resume(self):
        self.playing = True
        self.paused = False

    def is_playing(self):
        return self.playing

    def is_paused(self):
        return self.paused

    def is_connected(self):
        return self.connected

    async def disconnect(self, force=False):
        self.connected = False
        self.disconnects += 1


class FakeExtractor:
    def __init__(self):
        self.calls = []
        self.gate = None
        self.fail_titles = set()

    async def get_audio_info(self, url):
        self.calls.append(url)
        if self.gate:
            await self.gate.wait()
        if url in self.fail_titles:
            raise ExtractionError("unavailable")
        return {
            "audio_url": f"https://audio.invalid/{url}",
            "http_headers": {},
            "duration": 0,
        }


class FakeBot:
    def __init__(self, loop):
        self.loop = loop


class PlayerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.music = Music(FakeBot(asyncio.get_running_loop()))
        self.extractor = FakeExtractor()
        self.music.extractor = self.extractor
        self.voice = FakeVoice()
        self.queue = QueueManager(self.voice)
        self.music.queues[1] = self.queue
        self.music._create_source = self.make_source
        self.queue.worker_task = asyncio.create_task(
            self.music._player_worker(1, self.queue)
        )

    async def asyncTearDown(self):
        await self.music.close_session(1, "test_cleanup")

    def make_source(self, track):
        source = FakeSource()
        source.track_title = track.title
        return source

    def track(self, title):
        requester = NS(mention="@tester", display_name="tester")
        return Track(title, title, 0, requester)

    async def wait_for(self, predicate, timeout=1):
        async with asyncio.timeout(timeout):
            while not predicate():
                await asyncio.sleep(0.001)

    async def test_repeated_wake_has_one_player_and_preserves_order(self):
        self.extractor.gate = asyncio.Event()
        async with self.queue.lock:
            self.queue.add_many([self.track("one"), self.track("two")], 500)
            self.queue.wake.set()
            self.queue.wake.set()
        await self.wait_for(lambda: self.extractor.calls == ["one"])
        self.extractor.gate.set()
        await self.wait_for(lambda: self.voice.starts == ["one"])
        self.assertEqual([track.title for track in self.queue.queue], ["two"])
        self.voice.finish()
        await self.wait_for(lambda: self.voice.starts == ["one", "two"])
        self.assertEqual(self.extractor.calls, ["one", "two"])

    async def test_notification_failure_does_not_stop_audio(self):
        class BrokenChannel:
            async def send(self, **kwargs):
                raise PermissionError("no embed permission")

        self.queue.text_channel = BrokenChannel()
        async with self.queue.lock:
            self.queue.add_many([self.track("one"), self.track("two")], 500)
        await self.wait_for(lambda: self.voice.starts == ["one"])
        await asyncio.sleep(0.01)
        self.assertTrue(self.voice.is_playing())
        self.assertEqual([track.title for track in self.queue.queue], ["two"])

    async def test_stop_cancels_preparation_and_late_callback_is_ignored(self):
        self.extractor.gate = asyncio.Event()
        async with self.queue.lock:
            self.queue.add_many([self.track("one")], 500)
        await self.wait_for(lambda: self.extractor.calls == ["one"])
        await self.music.close_session(1, "stop_test")
        self.assertNotIn(1, self.music.queues)
        self.assertFalse(self.voice.starts)

    async def test_callback_from_closed_session_is_ignored(self):
        async with self.queue.lock:
            self.queue.add_many([self.track("one")], 500)
        await self.wait_for(lambda: self.voice.starts == ["one"])
        callback = self.voice.after
        old_future = self.queue.finish_future
        await self.music.close_session(1, "stop_test")
        callback(None)
        await asyncio.sleep(0)
        self.assertTrue(old_future.done())
        self.assertNotIn(1, self.music.queues)

    async def test_failed_track_has_bounded_retries_then_advances(self):
        self.extractor.fail_titles.add("bad")
        self.music.retry_delays = (0, 0)
        async with self.queue.lock:
            self.queue.add_many([self.track("bad"), self.track("good")], 500)
        await self.wait_for(lambda: self.voice.starts == ["good"])
        self.assertEqual(self.extractor.calls, ["bad", "bad", "bad", "good"])

    async def test_early_eof_has_bounded_retries(self):
        track = self.track("short")
        track.duration = 100
        self.music.retry_delays = (0, 0)
        async with self.queue.lock:
            self.queue.add_many([track, self.track("next")], 500)
        for expected in (1, 2, 3):
            await self.wait_for(lambda: len(self.voice.starts) == expected)
            self.voice.finish()
        await self.wait_for(lambda: self.voice.starts[-1] == "next")
        self.assertEqual(self.extractor.calls[:3], ["short", "short", "short"])

    async def test_skip_bypasses_track_loop(self):
        self.queue.loop_mode = "track"
        async with self.queue.lock:
            self.queue.add_many([self.track("one"), self.track("two")], 500)
        await self.wait_for(lambda: self.voice.starts == ["one"])
        self.assertTrue(await self.music._interrupt_current(self.queue, "skip"))
        await self.wait_for(lambda: self.voice.starts == ["one", "two"])

    async def test_new_track_cancels_idle_disconnect(self):
        self.music.idle_disconnect_seconds = 0.03
        self.queue.wake.set()
        await self.wait_for(lambda: self.queue.idle_task is not None)
        async with self.queue.lock:
            self.music._cancel_idle_timer(self.queue)
            self.queue.add_many([self.track("one")], 500)
        await self.wait_for(lambda: self.voice.starts == ["one"])
        await asyncio.sleep(0.05)
        self.assertTrue(self.voice.connected)


if __name__ == "__main__":
    unittest.main()
