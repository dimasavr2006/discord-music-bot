import unittest

from bot import MusicBot


class BotLoadingTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_extensions_load_and_commands_are_unique(self):
        bot = MusicBot()
        try:
            self.assertEqual(bot.tree.on_error, bot.on_tree_error)
            for extension in ("cogs.events", "cogs.music", "cogs.queue"):
                await bot.load_extension(extension)
            names = [command.name for command in bot.tree.get_commands()]
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(
                set(names),
                {
                    "clear",
                    "leave",
                    "loop",
                    "nowplaying",
                    "pause",
                    "play",
                    "queue",
                    "remove",
                    "resume",
                    "shuffle",
                    "skip",
                    "skipto",
                    "stop",
                    "volume",
                },
            )
        finally:
            await bot.close()


if __name__ == "__main__":
    unittest.main()
