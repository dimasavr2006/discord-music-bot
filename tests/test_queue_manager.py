import unittest
import time
from types import SimpleNamespace as NS

from utils.queue_manager import QueueManager
from utils.ytdl import Track


class QueueManagerTests(unittest.TestCase):
    def track(self, title):
        return Track(title, f"https://example.invalid/{title}", 10, NS())

    def test_skip_to_preserves_skipped_tracks_in_queue_loop(self):
        queue = QueueManager()
        current = self.track("current")
        queue.current = current
        queue.queue = [self.track("one"), self.track("target"), self.track("three")]
        queue.loop_mode = "queue"
        selected = queue.skip_to(1)
        queue.finish_current("skipto")
        self.assertEqual(selected.title, "target")
        self.assertEqual(
            [item.title for item in queue.queue], ["target", "three", "current", "one"]
        )

    def test_failed_track_is_removed_in_loop_modes(self):
        for mode in ("track", "queue"):
            with self.subTest(mode=mode):
                queue = QueueManager()
                queue.loop_mode = mode
                queue.current = self.track("bad")
                queue.finish_current("failed", failed=True)
                self.assertIsNone(queue.current)
                self.assertFalse(queue.queue)

    def test_pause_time_is_excluded_from_elapsed(self):
        queue = QueueManager()
        queue.begin_playing()
        queue.started_at = time.monotonic() - 20
        queue.pause_clock()
        queue.paused_at = time.monotonic() - 10
        self.assertLess(queue.elapsed(), 11)
        queue.resume_clock()
        self.assertLess(queue.elapsed(), 11)


if __name__ == "__main__":
    unittest.main()
