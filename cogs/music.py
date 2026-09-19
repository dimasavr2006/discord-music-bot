import asyncio
import logging
import re
import shlex
import time
from collections import defaultdict
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    IDLE_DISCONNECT_SECONDS,
    MAX_PLAYBACK_RETRIES,
    MAX_QUEUE_TRACKS,
    PLAYBACK_RETRY_DELAYS,
    PLAY_COOLDOWN_SECONDS,
)
from utils.queue_manager import QueueManager
from utils.ytdl import (
    ExtractionBusyError,
    ExtractionError,
    ExtractorPool,
    Track,
    format_duration,
)

logger = logging.getLogger(__name__)
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]+$")


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.queues: dict[int, QueueManager] = {}
        self.extractor = ExtractorPool()
        self._connection_locks: defaultdict[int, asyncio.Lock] = defaultdict(
            asyncio.Lock
        )
        self._play_cooldowns: dict[tuple[int, int], float] = {}
        self.retry_delays = PLAYBACK_RETRY_DELAYS
        self.idle_disconnect_seconds = IDLE_DISCONNECT_SECONDS

    def get_queue(self, guild_id: int) -> QueueManager | None:
        queue = self.queues.get(guild_id)
        return queue if queue and not queue.closed else None

    def _log(
        self,
        event: str,
        guild_id: int,
        queue: QueueManager | None = None,
        **fields: Any,
    ) -> None:
        details = " ".join(f"{key}={value!r}" for key, value in fields.items())
        logger.info(
            "event=%s guild_id=%s session=%s %s",
            event,
            guild_id,
            queue.session_id if queue else "none",
            details,
        )

    async def _send(
        self, interaction: discord.Interaction, content: str, *, ephemeral: bool = False
    ) -> None:
        if interaction.response.is_done():
            await interaction.followup.send(content, ephemeral=ephemeral)
        else:
            await interaction.response.send_message(content, ephemeral=ephemeral)

    def _is_admin(self, interaction: discord.Interaction) -> bool:
        permissions = getattr(interaction.user, "guild_permissions", None)
        return bool(permissions and permissions.administrator)

    async def require_controller(
        self, interaction: discord.Interaction, *, allow_admin: bool = False
    ) -> QueueManager | None:
        guild = interaction.guild
        if guild is None:
            await self._send(
                interaction,
                "This command can only be used in a server.",
                ephemeral=True,
            )
            return None
        queue = self.get_queue(guild.id)
        voice_client = guild.voice_client
        if allow_admin and self._is_admin(interaction) and voice_client:
            if queue is not None:
                return queue
            await self._send(
                interaction, "There is no active playback session.", ephemeral=True
            )
            return None
        user_voice = getattr(interaction.user, "voice", None)
        if (
            not user_voice
            or not voice_client
            or user_voice.channel != voice_client.channel
        ):
            await self._send(
                interaction,
                "You must be in the bot's voice channel to control playback.",
                ephemeral=True,
            )
            return None
        if queue is None:
            await self._send(interaction, "Nothing is playing!", ephemeral=True)
            return None
        return queue

    async def _ensure_voice(
        self, interaction: discord.Interaction
    ) -> QueueManager | None:
        guild = interaction.guild
        user_voice = getattr(interaction.user, "voice", None)
        if guild is None or not user_voice:
            await self._send(
                interaction, "You need to be in a voice channel!", ephemeral=True
            )
            return None
        async with self._connection_locks[guild.id]:
            voice_client = guild.voice_client
            if voice_client and voice_client.channel != user_voice.channel:
                await self._send(
                    interaction,
                    "The bot is already playing in another voice channel.",
                    ephemeral=True,
                )
                return None
            if not voice_client:
                try:
                    voice_client = await user_voice.channel.connect(
                        timeout=10, reconnect=True
                    )
                except Exception as exc:
                    logger.exception("event=voice_connect_failed guild_id=%s", guild.id)
                    await self._send(
                        interaction,
                        f"Could not connect to voice channel: {exc}",
                        ephemeral=True,
                    )
                    return None
            queue = self.get_queue(guild.id)
            if queue is None:
                queue = QueueManager(voice_client)
                self.queues[guild.id] = queue
            else:
                queue.voice_client = voice_client
            queue.text_channel = interaction.channel
            if queue.worker_task is None or queue.worker_task.done():
                queue.worker_task = asyncio.create_task(
                    self._player_worker(guild.id, queue),
                    name=f"music-player-{guild.id}",
                )
            return queue

    def _check_cooldown(self, guild_id: int, user_id: int) -> float:
        now = time.monotonic()
        key = (guild_id, user_id)
        remaining = PLAY_COOLDOWN_SECONDS - (now - self._play_cooldowns.get(key, 0.0))
        if remaining <= 0:
            self._play_cooldowns[key] = now
            return 0.0
        return remaining

    async def _run_preparation(self, queue: QueueManager, operation: Any) -> Any:
        task = asyncio.create_task(operation)
        queue.prepare_task = task
        try:
            return await task
        finally:
            if queue.prepare_task is task:
                queue.prepare_task = None

    async def _delay_retry(self, queue: QueueManager, delay: int) -> bool:
        try:
            await self._run_preparation(queue, asyncio.sleep(delay))
            return True
        except asyncio.CancelledError:
            if asyncio.current_task() and asyncio.current_task().cancelling():
                raise
            return False

    def _safe_before_options(self, headers: dict[str, Any]) -> str:
        options = [
            "-nostdin",
            "-reconnect",
            "1",
            "-reconnect_streamed",
            "1",
            "-reconnect_on_network_error",
            "1",
            "-reconnect_delay_max",
            "5",
        ]
        clean_headers = []
        for name, value in headers.items():
            if _HEADER_NAME.fullmatch(str(name)):
                clean_value = str(value).replace("\r", "").replace("\n", "")
                clean_headers.append(f"{name}: {clean_value}")
        if clean_headers:
            options.extend(["-headers", "\r\n".join(clean_headers) + "\r\n"])
        return " ".join(shlex.quote(item) for item in options)

    def _create_source(self, track: Track) -> discord.AudioSource:
        source = discord.FFmpegPCMAudio(
            track.audio_url,
            before_options=self._safe_before_options(track.http_headers or {}),
            options="-vn -loglevel warning",
        )
        return discord.PCMVolumeTransformer(source)

    def _resolve_playback(
        self,
        guild_id: int,
        queue: QueueManager,
        session_id: str,
        attempt_id: int,
        future: asyncio.Future,
        error: Exception | None,
    ) -> None:
        if (
            self.queues.get(guild_id) is queue
            and not queue.closed
            and queue.session_id == session_id
            and queue.attempt_id == attempt_id
            and not future.done()
        ):
            future.set_result(error)

    async def _notify_now_playing(self, queue: QueueManager, track: Track) -> None:
        if queue.text_channel is None:
            return
        embed = discord.Embed(
            title="Now Playing",
            description=f"[{track.title}]({track.url})",
            color=discord.Color.green(),
        )
        embed.add_field(
            name="Duration", value=format_duration(track.duration), inline=True
        )
        embed.add_field(name="Requested by", value=track.requester.mention, inline=True)
        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)
        try:
            await queue.text_channel.send(embed=embed)
        except Exception:
            logger.exception(
                "event=now_playing_notification_failed session=%s", queue.session_id
            )

    async def _notify_retry(
        self, queue: QueueManager, track: Track, retry: int
    ) -> None:
        if queue.text_channel is None:
            return
        try:
            await queue.text_channel.send(
                f"Playback of **{track.title}** ended early. Retrying ({retry}/{MAX_PLAYBACK_RETRIES})…"
            )
        except Exception:
            logger.exception(
                "event=retry_notification_failed session=%s", queue.session_id
            )

    def _consume_control(self, queue: QueueManager) -> str | None:
        reason = queue.control_reason
        queue.control_reason = None
        return reason

    async def _handle_attempt_failure(
        self, guild_id: int, queue: QueueManager, track: Track, reason: str
    ) -> bool:
        async with queue.lock:
            control = self._consume_control(queue)
            if control:
                queue.finish_current(control)
                return True
            if queue.retry_count >= MAX_PLAYBACK_RETRIES:
                self._log(
                    "track_failed",
                    guild_id,
                    queue,
                    track=track.title,
                    attempt=queue.attempt_id,
                    reason=reason,
                )
                queue.finish_current("failed", failed=True)
                return True
            queue.retry_count += 1
            retry = queue.retry_count
            delay = self.retry_delays[retry - 1]
            queue.state = "preparing"
        self._log(
            "track_retry",
            guild_id,
            queue,
            track=track.title,
            attempt=queue.attempt_id,
            retry=retry,
            reason=reason,
        )
        await self._notify_retry(queue, track, retry)
        completed = await self._delay_retry(queue, delay)
        if not completed:
            async with queue.lock:
                queue.finish_current(self._consume_control(queue) or "skip")
        return True

    async def _player_worker(self, guild_id: int, queue: QueueManager) -> None:
        try:
            while not queue.closed:
                await queue.wake.wait()
                queue.wake.clear()
                while not queue.closed:
                    async with queue.lock:
                        track = queue.select_next()
                        if track is None:
                            queue.state = "idle"
                            self._schedule_idle_disconnect(guild_id, queue)
                            break
                        self._cancel_idle_timer(queue)
                        attempt_id = queue.begin_attempt()
                        session_id = queue.session_id
                    self._log(
                        "track_preparing",
                        guild_id,
                        queue,
                        track=track.title,
                        attempt=attempt_id,
                        retry=queue.retry_count,
                    )

                    try:
                        audio_info = await self._run_preparation(
                            queue, self.extractor.get_audio_info(track.url)
                        )
                    except asyncio.CancelledError:
                        if (
                            asyncio.current_task()
                            and asyncio.current_task().cancelling()
                        ):
                            raise
                        async with queue.lock:
                            queue.finish_current(self._consume_control(queue) or "skip")
                        continue
                    except Exception as exc:
                        await self._handle_attempt_failure(
                            guild_id, queue, track, repr(exc)
                        )
                        continue

                    async with queue.lock:
                        if queue.closed or queue.session_id != session_id:
                            return
                        control = self._consume_control(queue)
                        if control:
                            queue.finish_current(control)
                            continue
                        track.audio_url = audio_info["audio_url"]
                        track.http_headers = audio_info.get("http_headers") or {}
                        if not track.duration:
                            track.duration = audio_info.get("duration") or 0

                    source: discord.AudioSource | None = None
                    try:
                        source = self._create_source(track)
                        source.volume = queue.volume
                        future = self.bot.loop.create_future()
                        async with queue.lock:
                            if queue.closed or queue.session_id != session_id:
                                source.cleanup()
                                return
                            control = self._consume_control(queue)
                            if control:
                                source.cleanup()
                                queue.finish_current(control)
                                continue
                            queue.finish_future = future
                            queue.begin_playing()

                        def after_playing(error: Exception | None) -> None:
                            self.bot.loop.call_soon_threadsafe(
                                self._resolve_playback,
                                guild_id,
                                queue,
                                session_id,
                                attempt_id,
                                future,
                                error,
                            )

                        queue.voice_client.play(source, after=after_playing)
                        source = None
                    except Exception as exc:
                        if source is not None:
                            source.cleanup()
                        async with queue.lock:
                            queue.finish_future = None
                        await self._handle_attempt_failure(
                            guild_id, queue, track, repr(exc)
                        )
                        continue

                    self._log(
                        "track_started",
                        guild_id,
                        queue,
                        track=track.title,
                        attempt=attempt_id,
                    )
                    await self._notify_now_playing(queue, track)
                    error = await future

                    async with queue.lock:
                        elapsed = queue.elapsed()
                        control = self._consume_control(queue)
                        queue.finish_future = None
                    early = bool(
                        not control
                        and track.duration > 0
                        and elapsed < track.duration * 0.9
                        and track.duration - elapsed > 10
                    )
                    reason = control or (
                        "error" if error else "early_eof" if early else "natural"
                    )
                    self._log(
                        "track_finished",
                        guild_id,
                        queue,
                        track=track.title,
                        attempt=attempt_id,
                        elapsed=round(elapsed, 2),
                        reason=reason,
                        error=repr(error) if error else None,
                    )
                    if control:
                        async with queue.lock:
                            queue.finish_current(control)
                        continue
                    if error or early:
                        await self._handle_attempt_failure(
                            guild_id, queue, track, reason
                        )
                        continue
                    async with queue.lock:
                        queue.finish_current("natural")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "event=player_worker_failed guild_id=%s session=%s",
                guild_id,
                queue.session_id,
            )
        finally:
            if queue.prepare_task and not queue.prepare_task.done():
                queue.prepare_task.cancel()

    def _cancel_idle_timer(self, queue: QueueManager) -> None:
        task = queue.idle_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
        queue.idle_task = None

    def _schedule_idle_disconnect(self, guild_id: int, queue: QueueManager) -> None:
        if queue.idle_task and not queue.idle_task.done():
            return
        session_id = queue.session_id

        async def disconnect_when_idle() -> None:
            try:
                await asyncio.sleep(self.idle_disconnect_seconds)
                async with queue.lock:
                    should_close = (
                        not queue.closed
                        and queue.session_id == session_id
                        and queue.state == "idle"
                        and queue.current is None
                        and not queue.queue
                    )
                if should_close:
                    await self.close_session(guild_id, "idle_timeout")
            except asyncio.CancelledError:
                pass

        queue.idle_task = asyncio.create_task(
            disconnect_when_idle(), name=f"music-idle-{guild_id}"
        )

    async def _interrupt_current(self, queue: QueueManager, reason: str) -> bool:
        async with queue.lock:
            if queue.current is None:
                return False
            queue.control_reason = reason
            prepare_task = queue.prepare_task
            voice_client = queue.voice_client
            should_stop = queue.state in {"playing", "paused"}
            queue.wake.set()
        if prepare_task and not prepare_task.done():
            prepare_task.cancel()
        if should_stop and voice_client:
            voice_client.stop()
        return True

    async def close_session(
        self, guild_id: int, reason: str, *, disconnect: bool = True
    ) -> None:
        queue = self.queues.get(guild_id)
        if queue is None:
            if disconnect:
                get_guild = getattr(self.bot, "get_guild", None)
                guild = get_guild(guild_id) if get_guild else None
                voice_client = guild.voice_client if guild else None
                if voice_client and voice_client.is_connected():
                    try:
                        await voice_client.disconnect(force=True)
                    except Exception:
                        logger.exception(
                            "event=voice_disconnect_failed guild_id=%s", guild_id
                        )
                logger.info(
                    "event=orphan_voice_closed guild_id=%s reason=%s",
                    guild_id,
                    reason,
                )
            return
        async with queue.lock:
            if queue.closed:
                return
            old_session = queue.session_id
            queue.invalidate()
            prepare_task = queue.prepare_task
            idle_task = queue.idle_task
            worker_task = queue.worker_task
            voice_client = queue.voice_client
            queue.queue.clear()
            queue.current = None
        for task in (prepare_task, idle_task):
            if task and not task.done() and task is not asyncio.current_task():
                task.cancel()
        if voice_client and (voice_client.is_playing() or voice_client.is_paused()):
            voice_client.stop()
        if (
            worker_task
            and not worker_task.done()
            and worker_task is not asyncio.current_task()
        ):
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass
        if disconnect and voice_client and voice_client.is_connected():
            try:
                await voice_client.disconnect(force=True)
            except Exception:
                logger.exception("event=voice_disconnect_failed guild_id=%s", guild_id)
        if self.queues.get(guild_id) is queue:
            del self.queues[guild_id]
        logger.info(
            "event=session_closed guild_id=%s session=%s reason=%s",
            guild_id,
            old_session,
            reason,
        )

    async def close_all(self) -> None:
        await asyncio.gather(
            *(
                self.close_session(guild_id, "shutdown")
                for guild_id in list(self.queues)
            ),
            return_exceptions=True,
        )

    @app_commands.command(
        name="play", description="Play a song or playlist from YouTube"
    )
    @app_commands.describe(
        query="Song name, YouTube video URL, or YouTube playlist URL"
    )
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()
        guild = interaction.guild
        if guild is None:
            await self._send(
                interaction,
                "This command can only be used in a server.",
                ephemeral=True,
            )
            return
        remaining = self._check_cooldown(guild.id, interaction.user.id)
        if remaining:
            await self._send(
                interaction,
                f"Please wait {remaining:.1f}s before using /play again.",
                ephemeral=True,
            )
            return
        queue = await self._ensure_voice(interaction)
        if queue is None:
            return
        self._log(
            "command", guild.id, queue, command="play", user_id=interaction.user.id
        )
        try:
            (
                tracks,
                playlist_title,
                extractor_truncated,
            ) = await self.extractor.extract_music(query, interaction.user)
        except ExtractionBusyError as exc:
            await self._send(interaction, str(exc), ephemeral=True)
            return
        except ExtractionError as exc:
            self._log("search_failed", guild.id, queue, reason=str(exc))
            await self._send(
                interaction, f"Could not load that request: {exc}", ephemeral=True
            )
            return
        if not tracks:
            await self._send(
                interaction, "No results or playable tracks found!", ephemeral=True
            )
            return
        async with queue.lock:
            session_ended = queue.closed or self.queues.get(guild.id) is not queue
            if session_ended:
                accepted = []
            else:
                self._cancel_idle_timer(queue)
                accepted = queue.add_many(tracks, MAX_QUEUE_TRACKS)
        if session_ended:
            await self._send(
                interaction,
                "The playback session ended. Run /play again.",
                ephemeral=True,
            )
            return
        if not accepted:
            await self._send(
                interaction,
                f"The queue is full ({MAX_QUEUE_TRACKS} tracks).",
                ephemeral=True,
            )
            return
        truncated = extractor_truncated or len(accepted) < len(tracks)
        if len(accepted) > 1:
            suffix = (
                " The request was truncated to the configured limit."
                if truncated
                else ""
            )
            await self._send(
                interaction,
                f"Added **{len(accepted)}** tracks from **{playlist_title or 'Playlist'}**.{suffix}",
            )
        else:
            await self._send(interaction, f"Added to queue: **{accepted[0].title}**")

    @app_commands.command(name="skip", description="Skip current song")
    async def skip(self, interaction: discord.Interaction):
        queue = await self.require_controller(interaction)
        if queue and await self._interrupt_current(queue, "skip"):
            self._log(
                "command",
                interaction.guild.id,
                queue,
                command="skip",
                user_id=interaction.user.id,
            )
            await self._send(interaction, "Skipped current song!")
        elif queue:
            await self._send(interaction, "Nothing is playing!", ephemeral=True)

    @app_commands.command(
        name="skipto", description="Skip directly to a position in the queue"
    )
    @app_commands.describe(position="Track number in the queue")
    async def skipto(self, interaction: discord.Interaction, position: int):
        queue = await self.require_controller(interaction)
        if queue is None:
            return
        async with queue.lock:
            target = queue.skip_to(position - 1)
        if target is None:
            await self._send(interaction, "Invalid track number!", ephemeral=True)
            return
        await self._interrupt_current(queue, "skipto")
        queue.wake.set()
        self._log(
            "command", interaction.guild.id, queue, command="skipto", position=position
        )
        await self._send(interaction, f"Skipped to **#{position}: {target.title}**!")

    @app_commands.command(name="stop", description="Stop playback and clear queue")
    async def stop(self, interaction: discord.Interaction):
        queue = await self.require_controller(interaction, allow_admin=True)
        if queue is None:
            return
        self._log(
            "command",
            interaction.guild.id,
            queue,
            command="stop",
            user_id=interaction.user.id,
        )
        await self.close_session(interaction.guild.id, "stop_command")
        await self._send(interaction, "Stopped and cleared queue!")

    @app_commands.command(name="leave", description="Disconnect bot from voice channel")
    async def leave(self, interaction: discord.Interaction):
        queue = await self.require_controller(interaction, allow_admin=True)
        if queue is None:
            return
        self._log(
            "command",
            interaction.guild.id,
            queue,
            command="leave",
            user_id=interaction.user.id,
        )
        await self.close_session(interaction.guild.id, "leave_command")
        await self._send(interaction, "Left voice channel!")

    @app_commands.command(name="pause", description="Pause playback")
    async def pause(self, interaction: discord.Interaction):
        queue = await self.require_controller(interaction)
        if queue and queue.voice_client.is_playing():
            async with queue.lock:
                queue.pause_clock()
                queue.voice_client.pause()
            self._log("command", interaction.guild.id, queue, command="pause")
            await self._send(interaction, "Paused!")
        elif queue:
            await self._send(interaction, "Nothing is playing!", ephemeral=True)

    @app_commands.command(name="resume", description="Resume playback")
    async def resume(self, interaction: discord.Interaction):
        queue = await self.require_controller(interaction)
        if queue and queue.voice_client.is_paused():
            async with queue.lock:
                queue.resume_clock()
                queue.voice_client.resume()
            self._log("command", interaction.guild.id, queue, command="resume")
            await self._send(interaction, "Resumed!")
        elif queue:
            await self._send(interaction, "Nothing is paused!", ephemeral=True)

    @app_commands.command(name="loop", description="Set loop mode")
    @app_commands.describe(mode="Loop mode: off, track, queue")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="Off", value="off"),
            app_commands.Choice(name="Track", value="track"),
            app_commands.Choice(name="Queue", value="queue"),
        ]
    )
    async def loop(
        self, interaction: discord.Interaction, mode: app_commands.Choice[str]
    ):
        queue = await self.require_controller(interaction)
        if queue is None:
            return
        async with queue.lock:
            queue.set_loop(mode.value)
        self._log(
            "command", interaction.guild.id, queue, command="loop", mode=mode.value
        )
        await self._send(interaction, f"Loop mode set to: **{mode.name}**")

    @app_commands.command(name="volume", description="Set volume (0-100)")
    async def volume(
        self, interaction: discord.Interaction, volume: app_commands.Range[int, 0, 100]
    ):
        queue = await self.require_controller(interaction)
        if queue is None:
            return
        async with queue.lock:
            queue.volume = volume / 100
            source = getattr(queue.voice_client, "source", None)
            if source is not None and hasattr(source, "volume"):
                source.volume = queue.volume
        self._log(
            "command", interaction.guild.id, queue, command="volume", volume=volume
        )
        await self._send(interaction, f"Volume set to: **{volume}%**")

    @app_commands.command(name="nowplaying", description="Show current song")
    async def nowplaying(self, interaction: discord.Interaction):
        guild = interaction.guild
        queue = self.get_queue(guild.id) if guild else None
        if queue is None:
            await self._send(interaction, "Nothing is playing!", ephemeral=True)
            return
        async with queue.lock:
            track = queue.current
            loop_mode = queue.loop_mode
            volume = queue.volume
            state = queue.state
        if track is None:
            await self._send(interaction, "Nothing is playing!", ephemeral=True)
            return
        embed = discord.Embed(
            title="Now Playing",
            description=f"[{track.title}]({track.url})",
            color=discord.Color.blue(),
        )
        embed.add_field(
            name="Duration", value=format_duration(track.duration), inline=True
        )
        embed.add_field(name="Requested by", value=track.requester.mention, inline=True)
        embed.add_field(name="State", value=state.capitalize(), inline=True)
        embed.add_field(name="Loop Mode", value=loop_mode.capitalize(), inline=True)
        embed.add_field(name="Volume", value=f"{int(volume * 100)}%", inline=True)
        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
