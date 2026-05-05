import discord
from discord.ext import commands

class Events(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member == self.bot.user:
            return
        
        if before.channel and not after.channel:
            voice_client = before.channel.guild.voice_client
            if voice_client and voice_client.channel == before.channel:
                members = [m for m in before.channel.members if not m.bot]
                if len(members) == 0:
                    await voice_client.disconnect()
                    music_cog = self.bot.get_cog('Music')
                    if music_cog and before.channel.guild.id in music_cog.queues:
                        del music_cog.queues[before.channel.guild.id]

    @commands.Cog.listener()
    async def on_command_error(self, ctx, error):
        if isinstance(error, commands.CommandNotFound):
            return
        await ctx.send(f"An error occurred: {str(error)}")

async def setup(bot):
    await bot.add_cog(Events(bot))
