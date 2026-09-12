import discord
from discord.ext import commands
from discord import app_commands
import asyncio
import traceback

from utils.ytdl import extract_music, get_audio_info, Track, format_duration
from utils.queue_manager import QueueManager

if not discord.opus.is_loaded():
    try:
        discord.opus.load_opus('libopus.so.0')
    except Exception:
        try:
            discord.opus.load_opus('opus')
        except Exception:
            pass

class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.queues = {}

    def get_queue(self, guild_id):
        if guild_id not in self.queues:
            self.queues[guild_id] = QueueManager()
        return self.queues[guild_id]

    async def ensure_voice(self, interaction: discord.Interaction):
        async def send_msg(text, ephemeral=True):
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=ephemeral)
            else:
                await interaction.response.send_message(text, ephemeral=ephemeral)

        if not interaction.user.voice:
            await send_msg("You need to be in a voice channel!", ephemeral=True)
            return None

        voice_channel = interaction.user.voice.channel
        guild_id = interaction.guild.id
        queue = self.get_queue(guild_id)

        try:
            if not interaction.guild.voice_client:
                queue.voice_client = await voice_channel.connect(timeout=10, reconnect=True)
            elif interaction.guild.voice_client.channel != voice_channel:
                await interaction.guild.voice_client.move_to(voice_channel)
                queue.voice_client = interaction.guild.voice_client
            else:
                queue.voice_client = interaction.guild.voice_client
        except Exception as e:
            await send_msg(f"Could not connect to voice channel: {e}", ephemeral=True)
            return None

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
                if guild_id in self.queues:
                    del self.queues[guild_id]
            return

        try:
            audio_info = await asyncio.to_thread(get_audio_info, track.url)
            track.audio_url = audio_info.get('audio_url')
            track.http_headers = audio_info.get('http_headers') or {}
            if not track.audio_url:
                raise ValueError(f"Could not get direct audio URL for {track.title}")
        except Exception as e:
            print(f"Error fetching fresh audio URL for {track.title}: {e}")
            await self.play_next(guild_id)
            return

        before_opts = '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5'
        ua = track.http_headers.get('User-Agent')
        if ua:
            before_opts += f' -user_agent "{ua}"'

        ffmpeg_opts = {
            'before_options': before_opts,
            'options': '-vn'
        }

        try:
            source = discord.FFmpegPCMAudio(track.audio_url, **ffmpeg_opts)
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
        except Exception as e:
            print(f"Error starting playback for {track.title}: {repr(e)}")
            traceback.print_exc()
            await self.play_next(guild_id)

    @app_commands.command(name="play", description="Play a song or playlist from YouTube")
    @app_commands.describe(query="Song name, YouTube video URL, or YouTube playlist URL")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()

        queue = await self.ensure_voice(interaction)
        if not queue:
            return

        try:
            tracks, playlist_title = await asyncio.to_thread(extract_music, query, interaction.user)
            if not tracks:
                await interaction.followup.send("No results or tracks found!")
                return

            for track in tracks:
                queue.add(track)

            if len(tracks) > 1:
                await interaction.followup.send(
                    f"Added **{len(tracks)}** tracks from playlist **{playlist_title or 'Playlist'}** to queue!"
                )
            else:
                track = tracks[0]
                if not queue.voice_client.is_playing() and not queue.current:
                    await interaction.followup.send(f"Started playing: **{track.title}**")
                else:
                    await interaction.followup.send(f"Added to queue: **{track.title}**")

            if not queue.voice_client.is_playing() and not queue.voice_client.is_paused():
                await self.play_next(interaction.guild.id)

        except Exception as e:
            print(f"Play command error: {repr(e)}")
            traceback.print_exc()
            if interaction.response.is_done():
                await interaction.followup.send(f"Error: {str(e)}")
            else:
                await interaction.response.send_message(f"Error: {str(e)}")

    @app_commands.command(name="skip", description="Skip current song")
    async def skip(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        if queue.voice_client and (queue.voice_client.is_playing() or queue.voice_client.is_paused()):
            queue.voice_client.stop()
            await interaction.response.send_message("Skipped current song!")
        else:
            await interaction.response.send_message("Nothing is playing!", ephemeral=True)

    @app_commands.command(name="skipto", description="Skip directly to a specific position in the queue")
    @app_commands.describe(position="Track number in the queue")
    async def skipto(self, interaction: discord.Interaction, position: int):
        queue = self.get_queue(interaction.guild.id)
        if queue.is_empty():
            await interaction.response.send_message("Queue is empty!", ephemeral=True)
            return

        if not 1 <= position <= len(queue.queue):
            await interaction.response.send_message(
                f"Invalid position! Choose a number between 1 and {len(queue.queue)}.",
                ephemeral=True
            )
            return

        target_track = queue.queue[position - 1]
        success = queue.skip_to(position - 1)

        if success:
            if queue.voice_client and (queue.voice_client.is_playing() or queue.voice_client.is_paused()):
                queue.voice_client.stop()
            await interaction.response.send_message(f"Skipped to **#{position}: {target_track.title}**!")
        else:
            await interaction.response.send_message("Failed to skip!", ephemeral=True)

    @app_commands.command(name="stop", description="Stop playback and clear queue")
    async def stop(self, interaction: discord.Interaction):
        queue = self.get_queue(interaction.guild.id)
        queue.clear()
        if queue.voice_client and (queue.voice_client.is_playing() or queue.voice_client.is_paused()):
            queue.voice_client.stop()
        if queue.voice_client:
            await queue.voice_client.disconnect()
        if interaction.guild.id in self.queues:
            del self.queues[interaction.guild.id]
        await interaction.response.send_message("Stopped and cleared queue!")

    @app_commands.command(name="leave", description="Disconnect bot from voice channel")
    async def leave(self, interaction: discord.Interaction):
        guild_id = interaction.guild.id
        queue = self.queues.get(guild_id)

        if interaction.guild.voice_client:
            if queue:
                queue.clear()
                if queue.voice_client and (queue.voice_client.is_playing() or queue.voice_client.is_paused()):
                    queue.voice_client.stop()
                if guild_id in self.queues:
                    del self.queues[guild_id]
            await interaction.guild.voice_client.disconnect()
            await interaction.response.send_message("Left voice channel!")
        else:
            await interaction.response.send_message("I'm not in a voice channel!", ephemeral=True)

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
