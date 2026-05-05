import discord
import asyncio

class QueueManager:
    def __init__(self):
        self.queue = []
        self.current = None
        self.loop_mode = 'off'  # off, track, queue
        self.volume = 1.0
        self.voice_client = None
        self.ctx = None

    def add(self, track):
        self.queue.append(track)

    def clear(self):
        self.queue.clear()
        self.current = None

    def remove(self, index):
        if 0 <= index < len(self.queue):
            return self.queue.pop(index)
        return None

    def shuffle(self):
        import random
        random.shuffle(self.queue)

    def is_empty(self):
        return len(self.queue) == 0

    def next_track(self):
        if self.loop_mode == 'track' and self.current:
            return self.current
        elif self.loop_mode == 'queue' and self.current:
            self.queue.append(self.current)
        
        if self.queue:
            self.current = self.queue.pop(0)
            return self.current
        
        self.current = None
        return None

    def set_loop(self, mode):
        if mode in ['off', 'track', 'queue']:
            self.loop_mode = mode
            return True
        return False
