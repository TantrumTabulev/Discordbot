"""Top-level help command for the game registry and LAN planner."""

import discord
from discord import app_commands
from discord.ext import commands


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="help", description="Learn how to use the game registry and LAN planner")
    async def help_command(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="Game Registry and LAN Planner",
            description="Use the slash commands below to find games, connect with interested players, and plan LAN events.",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="Games and interests",
            value=(
                "`/game add` adds a title with an optional description and URL.\n"
                "`/game browse` opens the catalogue; use **Bulk interests** to check multiple games.\n"
                "`/game search`, `/game info`, and `/game players` help find games and players.\n"
                "`/game interested`, `/game uninterested`, and `/game interests` manage your list.\n"
                "`/game ping` posts a notification and mentions everyone registered for that game.\n"
                "`/game remove` is limited to the game's creator or a server administrator."
            ),
            inline=False,
        )
        embed.add_field(
            name="LAN events",
            value=(
                "`/lan create` posts an event with its time and place in the configured planning channel.\n"
                "Use the event's **Attend / manage nominations** button to register. You can nominate all your game interests, "
                "curate them from the catalogue, or skip.\n"
                "`/lan nominate` reopens nomination management later; `/lan list` shows recent events."
            ),
            inline=False,
        )
        embed.add_field(
            name="How it works",
            value=(
                "Each server has its own persistent catalogue and interests. Most personal command responses are private. "
                "Any member can add games and register interest. Activity logging and LAN planning channels are configured by the bot host."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Help(bot))
