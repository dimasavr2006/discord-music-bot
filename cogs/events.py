import asyncio
import logging

from discord.ext import commands

from config import VOICE_RECONNECT_GRACE_SECONDS

logger = logging.getLogger(__name__)


class Events(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.voice_reconnect_grace_seconds = VOICE_RECONNECT_GRACE_SECONDS
        self._disconnect_tasks: dict[int, asyncio.Task] = {}

    def cog_unload(self):
        for task in self._disconnect_tasks.values():
            task.cancel()
        self._disconnect_tasks.clear()

    def _cancel_disconnect_check(self, guild_id: int) -> None:
        task = self._disconnect_tasks.pop(guild_id, None)
        if task and not task.done():
            task.cancel()

    def _schedule_disconnect_check(self, guild, music) -> None:
        self._cancel_disconnect_check(guild.id)

        async def close_if_still_disconnected() -> None:
            current_task = asyncio.current_task()
            try:
                await asyncio.sleep(self.voice_reconnect_grace_seconds)
                voice_client = guild.voice_client
                if (
                    voice_client
                    and voice_client.channel
                    and voice_client.is_connected()
                ):
                    logger.info(
                        "event=voice_reconnect_recovered guild_id=%s", guild.id
                    )
                    return
                await music.close_session(
                    guild.id, "bot_disconnected", disconnect=False
                )
            except asyncio.CancelledError:
                pass
            finally:
                if self._disconnect_tasks.get(guild.id) is current_task:
                    self._disconnect_tasks.pop(guild.id, None)

        self._disconnect_tasks[guild.id] = asyncio.create_task(
            close_if_still_disconnected(),
            name=f"voice-disconnect-check-{guild.id}",
        )

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        music = self.bot.get_cog("Music")
        if music is None:
            return
        guild = member.guild
        if member == self.bot.user:
            if before.channel and after.channel is None:
                self._schedule_disconnect_check(guild, music)
            elif after.channel is not None:
                self._cancel_disconnect_check(guild.id)
            return
        voice_client = guild.voice_client
        if not voice_client or not voice_client.channel:
            return
        if (
            before.channel == voice_client.channel
            or after.channel == voice_client.channel
        ):
            listeners = [
                candidate
                for candidate in voice_client.channel.members
                if not candidate.bot
            ]
            if not listeners:
                await music.close_session(guild.id, "last_listener_left")

    @commands.Cog.listener()
    async def on_command_error(self, ctx, error):
        if isinstance(error, commands.CommandNotFound):
            return
        logger.error(
            "event=prefix_command_error",
            exc_info=(type(error), error, error.__traceback__),
        )
        await ctx.send("An unexpected error occurred.")


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))
