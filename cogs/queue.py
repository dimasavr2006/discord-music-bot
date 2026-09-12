import discord
from discord.ext import commands
from discord import app_commands

from utils.ytdl import format_duration

class QueueView(discord.ui.View):
    def __init__(self, queue, page=0):
        super().__init__(timeout=60)
        self.queue = queue
        self.page = page
        self.items_per_page = 10

    def get_embed(self):
        start = self.page * self.items_per_page
        end = start + self.items_per_page
        page_items = self.queue[start:end]

        embed = discord.Embed(
            title="Queue",
            description=f"Total tracks: {len(self.queue)}",
            color=discord.Color.purple()
        )

        for i, track in enumerate(page_items, start=start + 1):
            embed.add_field(
                name=f"{i}. {track.title[:50]}",
                value=f"Duration: {format_duration(track.duration)} | Requested by: {track.requester.display_name}",
                inline=False
            )

        total_pages = max(1, (len(self.queue) - 1) // self.items_per_page + 1)
        embed.set_footer(text=f"Page {self.page + 1}/{total_pages}")
        return embed

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.page > 0:
            self.page -= 1
            await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        total_pages = max(1, (len(self.queue) - 1) // self.items_per_page + 1)
        if self.page + 1 < total_pages:
            self.page += 1
            await interaction.response.edit_message(embed=self.get_embed(), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

class QueueCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.music_cog = None

    def get_music_cog(self):
        if not self.music_cog:
            self.music_cog = self.bot.get_cog('Music')
        return self.music_cog

    @app_commands.command(name="queue", description="Show the current queue")
    async def queue(self, interaction: discord.Interaction):
        music = self.get_music_cog()
        if not music:
            await interaction.response.send_message("Music system not available!", ephemeral=True)
            return

        queue_manager = music.get_queue(interaction.guild.id)

        if queue_manager.is_empty() and not queue_manager.current:
            await interaction.response.send_message("Queue is empty!", ephemeral=True)
            return

        view = QueueView(queue_manager.queue)
        await interaction.response.send_message(embed=view.get_embed(), view=view)

    @app_commands.command(name="clear", description="Clear all tracks in queue")
    async def clear(self, interaction: discord.Interaction):
        music = self.get_music_cog()
        if not music:
            await interaction.response.send_message("Music system not available!", ephemeral=True)
            return

        queue_manager = music.get_queue(interaction.guild.id)
        if queue_manager.is_empty():
            await interaction.response.send_message("Queue is already empty!", ephemeral=True)
            return

        queue_manager.queue.clear()
        await interaction.response.send_message("Queue cleared!")

    @app_commands.command(name="remove", description="Remove a song from queue")
    @app_commands.describe(index="Song number in queue")
    async def remove(self, interaction: discord.Interaction, index: int):
        music = self.get_music_cog()
        if not music:
            await interaction.response.send_message("Music system not available!", ephemeral=True)
            return

        queue_manager = music.get_queue(interaction.guild.id)
        track = queue_manager.remove(index - 1)

        if track:
            await interaction.response.send_message(f"Removed: **{track.title}**")
        else:
            await interaction.response.send_message("Invalid track number!", ephemeral=True)

    @app_commands.command(name="shuffle", description="Shuffle the queue")
    async def shuffle(self, interaction: discord.Interaction):
        music = self.get_music_cog()
        if not music:
            await interaction.response.send_message("Music system not available!", ephemeral=True)
            return

        queue_manager = music.get_queue(interaction.guild.id)
        queue_manager.shuffle()
        await interaction.response.send_message("Queue shuffled!")

async def setup(bot):
    await bot.add_cog(QueueCommands(bot))
