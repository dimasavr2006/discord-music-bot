import asyncio
import json
import logging
import os
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from config import HEARTBEAT_FILE, HEARTBEAT_INTERVAL_SECONDS
from utils.logging_config import configure_logging

load_dotenv()
configure_logging()
logger = logging.getLogger(__name__)


class MusicBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(
            command_prefix=os.getenv("COMMAND_PREFIX", "!"), intents=intents
        )
        self.tree.on_error = self.on_tree_error
        self.heartbeat_task: asyncio.Task | None = None

    async def setup_hook(self) -> None:
        for filename in sorted(os.listdir("./cogs")):
            if filename.endswith(".py") and filename != "__init__.py":
                await self.load_extension(f"cogs.{filename[:-3]}")
        synced = await self.tree.sync()
        logger.info("event=commands_synced count=%s", len(synced))
        self.heartbeat_task = asyncio.create_task(
            self._heartbeat(), name="health-heartbeat"
        )

    async def on_ready(self) -> None:
        logger.info("event=ready user=%s guild_count=%s", self.user, len(self.guilds))

    async def on_tree_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        logger.error(
            "event=slash_command_error guild_id=%s command=%s",
            interaction.guild_id,
            getattr(interaction.command, "name", "unknown"),
            exc_info=(type(error), error, error.__traceback__),
        )
        message = "An unexpected error occurred while running that command."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            logger.exception(
                "event=slash_error_response_failed guild_id=%s", interaction.guild_id
            )

    async def _heartbeat(self) -> None:
        target = Path(HEARTBEAT_FILE)
        temporary = target.with_suffix(".tmp")
        try:
            while not self.is_closed():
                temporary.write_text(
                    json.dumps({"timestamp": time.time(), "ready": self.is_ready()}),
                    encoding="utf-8",
                )
                os.replace(temporary, target)
                await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            pass

    async def close(self) -> None:
        music = self.get_cog("Music")
        if music:
            await music.close_all()
        if self.heartbeat_task:
            self.heartbeat_task.cancel()
            await asyncio.gather(self.heartbeat_task, return_exceptions=True)
        await super().close()


bot = MusicBot()


async def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not configured")
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
