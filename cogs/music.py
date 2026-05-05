import discord
from discord.ext import commands
from discord import app_commands
import asyncio

from utils.ytdl import search_youtube, get_audio_info, Track, FFMPEG_OPTIONS, format_duration
from utils.queue_manager import QueueManager

class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.queues = {}

    def get_queue(self, guild_id):
        if guild_id not in self.queues:
            self.queues[guild_id] = QueueManager()
        return self.queues[guild_id]

    async def ensure_voice(self, interaction: discord.Interaction):
        if not interaction.user.voice:
            await interaction.response.send_message("You need to be in a voice channel!", ephemeral=True)
            return None
        
        voice_channel = interaction.user.voice.channel
        guild_id = interaction.guild.id
        queue = self.get_queue(guild_id)

        if not interaction.guild.voice_client:
            queue.voice_client = await voice_channel.connect()
        elif interaction.guild.voice_client.channel != voice_channel:
            await interaction.guild.voice_client.move_to(voice_channel)
            queue.voice_client = interaction.guild.voice_client
        else:
            queue.voice_client = interaction.guild.voice_client

        queue.ctx = interaction
        return queue

    async def play_next(self, guild_id):
        queue = self.get_queue(guild_id)
        
        if queue.voice_client and queue.voice_client.is_playing():
            queue.voice_client.stop()

        track = queue.next_track()
        if not track:
            await asyncio.sleep(60)
            if queue.voice_client and not queue.voice_client.is_playing():
                await queue.voice_client.disconnect()
                del self.queues[guild_id]
            return

        source = discord.FFmpegPCMAudio(track.audio_url, **FFMPEG_OPTIONS)
        source = discord.PCMVolumeTransformer(source, volume=queue.volume)

        def after_playing(error):
            if error:
                print(f"Playback error: {error}")
            coro = self.play_next(guild_id)
            fut = asyncio.run_coroutine_threadsafe(coro, self.bot.loop)
            try:
                fut.result()
            except Exception as e:
                print(f"Error in after_playing: {e}")

        queue.voice_client.play(source, after=after_playing)
        
        embed = discord.Embed(
            title="Now Playing",
            description=f"[{track.title}]({track.url})",
            color=discord.Color.green()
        )
        embed.add_field(name="Duration", value=format_duration(track.duration), inline=True)
        embed.add_field(name="Requested by", value=track.requester.mention, inline=True)
        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)
        
        if queue.ctx:
            await queue.ctx.channel.send(embed=embed)

    @app_commands.command(name="play", description="Play a song from YouTube")
    @app_commands.describe(query="Song name or YouTube URL")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()
        
        queue = await self.ensure_voice(interaction)
        if not queue:
            return

        try:
            entries = search_youtube(query, max_results=1)
            if not entries:
                await interaction.followup.send("No results found!")
                return

            info = entries[0]
            video_url = info.get('webpage_url') or info.get('url')
            
            audio_info = get_audio_info(video_url)
            
            track = Track(
                title=audio_info['title'],
                url=audio_info['url'],
                duration=audio_info['duration'],
                requester=interaction.user,
                thumbnail=audio_info['thumbnail'],
                audio_url=audio_info['audio_url']
            )

            queue.add(track)

            if not queue.voice_client.is_playing():
                await self.play_next(interaction.guild.id)
                await interaction.followup.send(f"Started playing: **{track.title}**")
            else:
                await interaction.followup.send(f"Added to queue: **{track.title}**")

        except Exception as e:
            await interaction.followup.send(f"Error: {str(e)}")

    @app_commands.command(name="skip", description="Skip current song")
    async def skip(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        if queue.voice_client and queue.voice_client.is_playing():
            queue.voice_client.stop()
            await interaction.response.send_message("Skipped current song!")
        else:
            await interaction.response.send_message("Nothing is playing!", ephemeral=True)

    @app_commands.command(name="stop", description="Stop playback and clear queue")
    async def stop(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        queue.clear()
        if queue.voice_client and queue.voice_client.is_playing():
            queue.voice_client.stop()
        if queue.voice_client:
            await queue.voice_client.disconnect()
        del self.queues[interaction.guild.id]
        await interaction.response.send_message("Stopped and cleared queue!")

    @app_commands.command(name="pause", description="Pause playback")
    async def pause(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        if queue.voice_client and queue.voice_client.is_playing():
            queue.voice_client.pause()
            await interaction.response.send_message("Paused!")
        else:
            await interaction.response.send_message("Nothing is playing!", ephemeral=True)

    @app_commands.command(name="resume", description="Resume playback")
    async def resume(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        if queue.voice_client and queue.voice_client.is_paused():
            queue.voice_client.resume()
            await interaction.response.send_message("Resumed!")
        else:
            await interaction.response.send_message("Nothing is paused!", ephemeral=True)

    @app_commands.command(name="loop", description="Set loop mode")
    @app_commands.describe(mode="Loop mode: off, track, queue")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Off", value="off"),
        app_commands.Choice(name="Track", value="track"),
        app_commands.Choice(name="Queue", value="queue"),
    ])
    async def loop(self, interaction: discord.Interaction, mode: app_commands.Choice[str]):
        queue = self.get_queue(interaction.guild.id)
        queue.set_loop(mode.value)
        await interaction.response.send_message(f"Loop mode set to: **{mode.name}**")

    @app_commands.command(name="volume", description="Set volume (0-100)")
    @app_commands.describe(volume="Volume level")
    async def volume(self, interaction: discord.Interaction, volume: int):
        if not 0 <= volume <= 100:
            await interaction.response.send_message("Volume must be between 0 and 100!", ephemeral=True)
            return
        
        queue = self.get_queue(interaction.guild.id)
        queue.volume = volume / 100
        
        if queue.voice_client and queue.voice_client.source:
            queue.voice_client.source.volume = queue.volume
        
        await interaction.response.send_message(f"Volume set to: **{volume}%**")

    @app_commands.command(name="nowplaying", description="Show current song")
    async def nowplaying(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        if not queue.current:
            await interaction.response.send_message("Nothing is playing!", ephemeral=True)
            return
        
        track = queue.current
        embed = discord.Embed(
            title="Now Playing",
            description=f"[{track.title}]({track.url})",
            color=discord.Color.blue()
        )
        embed.add_field(name="Duration", value=format_duration(track.duration), inline=True)
        embed.add_field(name="Requested by", value=track.requester.mention, inline=True)
        embed.add_field(name="Loop Mode", value=queue.loop_mode.capitalize(), inline=True)
        embed.add_field(name="Volume", value=f"{int(queue.volume * 100)}%", inline=True)
        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)
        
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(Music(bot))
