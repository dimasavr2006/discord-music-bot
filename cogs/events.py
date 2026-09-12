import logging

from discord.ext import commands

logger = logging.getLogger(__name__)


class Events(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        music = self.bot.get_cog("Music")
        if music is None:
            return
        guild = member.guild
        if member == self.bot.user:
            if before.channel and after.channel is None:
                await music.close_session(
                    guild.id, "bot_disconnected", disconnect=False
                )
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
