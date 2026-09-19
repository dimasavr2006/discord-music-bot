import asyncio
import unittest
from types import SimpleNamespace as NS

from cogs.events import Events
from cogs.music import Music


class FakeVoice:
    def __init__(self, channel=None, connected=True):
        self.channel = channel
        self.connected = connected
        self.disconnects = 0

    def is_connected(self):
        return self.connected

    async def disconnect(self, force=False):
        self.connected = False
        self.disconnects += 1


class FakeMusic:
    def __init__(self):
        self.closed = []

    async def close_session(self, guild_id, reason, *, disconnect=True):
        self.closed.append((guild_id, reason, disconnect))


class FakeEventsBot:
    def __init__(self, user, music):
        self.user = user
        self.music = music

    def get_cog(self, name):
        return self.music if name == "Music" else None


class VoiceEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_bot_disconnect_preserves_session_after_recovery(self):
        guild = NS(id=1, voice_client=None)
        user = NS(guild=guild)
        music = FakeMusic()
        events = Events(FakeEventsBot(user, music))
        events.voice_reconnect_grace_seconds = 0.02
        channel = NS(members=[])
        voice = FakeVoice(channel=None, connected=False)
        guild.voice_client = voice

        await events.on_voice_state_update(
            user, NS(channel=channel), NS(channel=None)
        )
        voice.channel = channel
        voice.connected = True
        await asyncio.sleep(0.04)

        self.assertEqual(music.closed, [])
        events.cog_unload()

    async def test_confirmed_bot_disconnect_closes_session_after_grace(self):
        guild = NS(id=2, voice_client=None)
        user = NS(guild=guild)
        music = FakeMusic()
        events = Events(FakeEventsBot(user, music))
        events.voice_reconnect_grace_seconds = 0.01

        await events.on_voice_state_update(
            user, NS(channel=NS(members=[])), NS(channel=None)
        )
        await asyncio.sleep(0.03)

        self.assertEqual(music.closed, [(2, "bot_disconnected", False)])
        events.cog_unload()


class FakeMusicBot:
    def __init__(self, guild):
        self.guild = guild
        self.loop = asyncio.get_running_loop()

    def get_guild(self, guild_id):
        return self.guild if self.guild.id == guild_id else None


class OrphanVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_session_disconnects_voice_without_queue(self):
        voice = FakeVoice(channel=NS(members=[]), connected=True)
        guild = NS(id=3, voice_client=voice)
        music = Music(FakeMusicBot(guild))

        await music.close_session(3, "last_listener_left")

        self.assertEqual(voice.disconnects, 1)
        self.assertFalse(voice.connected)


if __name__ == "__main__":
    unittest.main()
