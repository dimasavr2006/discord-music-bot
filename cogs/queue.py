import contextlib
import math

import discord
from discord import app_commands
from discord.ext import commands

from utils.ytdl import format_duration


class QueueView(discord.ui.View):
    def __init__(self, music, guild_id: int, page: int = 0):
        super().__init__(timeout=60)
        self.music = music
        self.guild_id = guild_id
        self.page = page
        self.items_per_page = 10
        self.message: discord.Message | None = None

    async def get_embed(self) -> discord.Embed:
        queue = self.music.get_queue(self.guild_id)
        if queue is None:
            return discord.Embed(
                title="Queue", description="The playback session has ended."
            )
        async with queue.lock:
            tracks = list(queue.queue)
            current = queue.current
        total_pages = max(1, math.ceil(len(tracks) / self.items_per_page))
        self.page = min(self.page, total_pages - 1)
        start = self.page * self.items_per_page
        page_items = tracks[start : start + self.items_per_page]
        embed = discord.Embed(
            title="Queue",
            description=f"Waiting tracks: {len(tracks)}",
            color=discord.Color.purple(),
        )
        if current:
            embed.add_field(
                name=f"Now: {current.title[:80]}",
                value=f"Duration: {format_duration(current.duration)}",
                inline=False,
            )
        for index, track in enumerate(page_items, start=start + 1):
            embed.add_field(
                name=f"{index}. {track.title[:80]}",
                value=(
                    f"Duration: {format_duration(track.duration)} | "
                    f"Requested by: {track.requester.display_name}"
                ),
                inline=False,
            )
        embed.set_footer(text=f"Page {self.page + 1}/{total_pages}")
        self.prev.disabled = self.page == 0
        self.next.disabled = self.page + 1 >= total_pages
        return embed

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page > 0:
            self.page -= 1
        await interaction.response.edit_message(embed=await self.get_embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await interaction.response.edit_message(embed=await self.get_embed(), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            with contextlib.suppress(discord.HTTPException, discord.NotFound):
                await self.message.edit(view=self)


class QueueCommands(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def get_music(self):
        return self.bot.get_cog("Music")

    @app_commands.command(name="queue", description="Show the current queue")
    async def queue(self, interaction: discord.Interaction):
        music = self.get_music()
        guild = interaction.guild
        queue = music.get_queue(guild.id) if music and guild else None
        if queue is None:
            await interaction.response.send_message("Queue is empty!", ephemeral=True)
            return
        async with queue.lock:
            empty = not queue.queue and queue.current is None
        if empty:
            await interaction.response.send_message("Queue is empty!", ephemeral=True)
            return
        view = QueueView(music, guild.id)
        await interaction.response.send_message(embed=await view.get_embed(), view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="clear", description="Clear all waiting tracks")
    async def clear(self, interaction: discord.Interaction):
        music = self.get_music()
        queue = await music.require_controller(interaction) if music else None
        if queue is None:
            return
        async with queue.lock:
            count = len(queue.queue)
            queue.queue.clear()
        music._log("command", interaction.guild.id, queue, command="clear", count=count)
        await interaction.response.send_message(
            f"Cleared **{count}** waiting track{'s' if count != 1 else ''}!"
        )

    @app_commands.command(name="remove", description="Remove a song from queue")
    @app_commands.describe(index="Song number in queue")
    async def remove(self, interaction: discord.Interaction, index: int):
        music = self.get_music()
        queue = await music.require_controller(interaction) if music else None
        if queue is None:
            return
        async with queue.lock:
            track = queue.remove(index - 1)
        if track:
            music._log(
                "command", interaction.guild.id, queue, command="remove", index=index
            )
            await interaction.response.send_message(f"Removed: **{track.title}**")
        else:
            await interaction.response.send_message(
                "Invalid track number!", ephemeral=True
            )

    @app_commands.command(name="shuffle", description="Shuffle the queue")
    async def shuffle(self, interaction: discord.Interaction):
        music = self.get_music()
        queue = await music.require_controller(interaction) if music else None
        if queue is None:
            return
        async with queue.lock:
            queue.shuffle()
        music._log("command", interaction.guild.id, queue, command="shuffle")
        await interaction.response.send_message("Queue shuffled!")


async def setup(bot: commands.Bot):
    await bot.add_cog(QueueCommands(bot))
