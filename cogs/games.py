"""Commands and interactive UI for games and player interests."""

from __future__ import annotations

import logging
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands

from database import Game, normalize_name

log = logging.getLogger(__name__)
PAGE_SIZE = 8
BULK_PAGE_SIZE = 25


def guild_id(interaction: discord.Interaction) -> int | None:
    return interaction.guild_id


def game_embed(game: Game, interested: bool = False) -> discord.Embed:
    embed = discord.Embed(title=game.name, url=game.url, description=game.description or "No description provided.", color=discord.Color.blurple())
    embed.add_field(name="Genre", value=game.genre or "Not specified", inline=True)
    embed.add_field(name="Platform", value=game.platform or "Not specified", inline=True)
    embed.add_field(name="Interested players", value=str(game.interested_count), inline=True)
    if game.max_players:
        embed.add_field(name="Maximum players", value=str(game.max_players), inline=True)
    embed.set_footer(text=f"Game #{game.id}" + (" • You are interested" if interested else ""))
    return embed


class GameDetailView(discord.ui.View):
    def __init__(self, cog: "Games", game_id: int, owner_id: int):
        super().__init__(timeout=300)
        self.cog, self.game_id, self.owner_id = cog, game_id, owner_id

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        try:
            message = await self.message if self.message else None
            if message:
                await message.edit(view=None)
        except discord.HTTPException:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This menu belongs to someone else. Use `/game browse` to open your own.", ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, interested: bool | None = None):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("This control only works in a server.", ephemeral=True)
            return
        game = await self.cog.bot.db.get_game(gid, self.game_id)
        if game is None:
            await interaction.response.edit_message(content="This game is no longer in the catalogue.", embed=None, view=None)
            return
        mine = await self.cog.bot.db.has_interest(gid, self.game_id, interaction.user.id)
        users = await self.cog.bot.db.interested_users(gid, self.game_id)
        embed = game_embed(game, mine)
        embed.add_field(name="Interested players", value=("\n".join(f"<@{uid}>" for uid in users[:20]) or "No one yet") + (f"\n…and {len(users)-20} more" if len(users) > 20 else ""), inline=False)
        self.interest.label = "Remove interest" if mine else "Register interest"
        self.interest.style = discord.ButtonStyle.secondary if mine else discord.ButtonStyle.success
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Register interest", style=discord.ButtonStyle.success)
    async def interest(self, interaction: discord.Interaction, button: discord.ui.Button):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("This control only works in a server.", ephemeral=True)
            return
        game = await self.cog.bot.db.get_game(gid, self.game_id)
        if game is None:
            await interaction.response.edit_message(content="This game is no longer in the catalogue.", embed=None, view=None)
            return
        mine = await self.cog.bot.db.has_interest(gid, self.game_id, interaction.user.id)
        changed = await self.cog.bot.db.set_interest(gid, self.game_id, interaction.user.id, not mine)
        await self.refresh(interaction)
        if not mine and changed:
            await self.cog.bot.log_activity(gid, f"Interest added in <#{gid}>: <@{interaction.user.id}> is interested in **{game.name}**.")

    @discord.ui.button(label="Refresh", style=discord.ButtonStyle.secondary)
    async def refresh_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.refresh(interaction)


class GameSelect(discord.ui.Select):
    def __init__(self, games: list[Game], cog: "Games", owner_id: int):
        options = [discord.SelectOption(label=g.name[:100], description=f"{g.interested_count} interested • Game #{g.id}"[:100], value=str(g.id)) for g in games]
        super().__init__(placeholder="Choose a game to see details", options=options, min_values=1, max_values=1)
        self.cog, self.owner_id = cog, owner_id

    async def callback(self, interaction: discord.Interaction):
        view: GameListView = self.view  # type: ignore[assignment]
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This menu belongs to someone else. Use `/game browse` to open your own.", ephemeral=True)
            return
        await view.show_game(interaction, int(self.values[0]))


class GameListView(discord.ui.View):
    def __init__(self, cog: "Games", owner_id: int, page: int, total: int, games: list[Game], query: str | None = None):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.page, self.total, self.query = cog, owner_id, page, total, query
        if games:
            self.add_item(GameSelect(games, cog, owner_id))
        self.previous.disabled = page <= 0
        self.next.disabled = (page + 1) * PAGE_SIZE >= total
        self.bulk_interests.disabled = total == 0

    async def on_timeout(self) -> None:
        try:
            message = await self.message if self.message else None
            if message:
                await message.edit(view=None)
        except discord.HTTPException:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This menu belongs to someone else. Use `/game browse` to open your own.", ephemeral=True)
            return False
        return True

    def listing_embed(self, games: list[Game]) -> discord.Embed:
        title = "Game search" if self.query else "Game catalogue"
        embed = discord.Embed(title=title, description="Choose a game below to see its details and player list.", color=discord.Color.blurple())
        embed.add_field(name="Games", value="\n".join(f"**{g.name}** · {g.interested_count} interested" for g in games) or "No games found.", inline=False)
        embed.set_footer(text=f"Page {self.page + 1} • {self.total} game(s)")
        return embed

    async def show_game(self, interaction: discord.Interaction, game_id: int):
        gid = guild_id(interaction)
        game = await self.cog.bot.db.get_game(gid, game_id) if gid else None
        if game is None:
            await interaction.response.send_message("That game is no longer available.", ephemeral=True)
            return
        mine = await self.cog.bot.db.has_interest(gid, game_id, interaction.user.id)
        users = await self.cog.bot.db.interested_users(gid, game_id)
        embed = game_embed(game, mine)
        embed.add_field(name="Interested players", value=("\n".join(f"<@{uid}>" for uid in users[:20]) or "No one yet") + (f"\n…and {len(users)-20} more" if len(users) > 20 else ""), inline=False)
        await interaction.response.edit_message(embed=embed, view=GameDetailView(self.cog, game_id, self.owner_id))

    async def turn_page(self, interaction: discord.Interaction, page: int):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("This control only works in a server.", ephemeral=True)
            return
        games = await self.cog.bot.db.list_games(gid, PAGE_SIZE, page * PAGE_SIZE, self.query)
        view = GameListView(self.cog, self.owner_id, page, self.total, games, self.query)
        await interaction.response.edit_message(embed=view.listing_embed(games), view=view)

    @discord.ui.button(label="Bulk interests", style=discord.ButtonStyle.primary)
    async def bulk_interests(self, interaction: discord.Interaction, button: discord.ui.Button):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("This control only works in a server.", ephemeral=True)
            return
        view = await BulkInterestView.create(self.cog, interaction.user.id, gid, 0, self.query)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.turn_page(interaction, max(0, self.page - 1))

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.turn_page(interaction, self.page + 1)


class BulkInterestSelect(discord.ui.Select):
    def __init__(self, view: "BulkInterestView"):
        options = [
            discord.SelectOption(
                label=game.name[:100], value=str(game.id),
                description=f"{game.interested_count} interested"[:100],
                default=game.id in view.selected_ids,
            )
            for game in view.games
        ]
        super().__init__(placeholder="Select all games you want to play", options=options,
                         min_values=0, max_values=max(1, len(options)))
        self.bulk_view = view

    async def callback(self, interaction: discord.Interaction):
        view = self.bulk_view
        selected = {int(value) for value in self.values}
        added_ids = await view.cog.bot.db.set_page_interests(
            view.guild_id, interaction.user.id, [game.id for game in view.games], selected,
        )
        added = [game.name for game in view.games if game.id in added_ids]
        refreshed = await BulkInterestView.create(view.cog, view.owner_id, view.guild_id, view.page, view.query)
        await interaction.response.edit_message(embed=refreshed.embed(), view=refreshed)
        if added:
            prefix = f"Interest added in <#{view.guild_id}>: <@{interaction.user.id}> selected "
            current = ""
            for name in added:
                part = f"**{name}**, "
                if len(prefix) + len(current) + len(part) > 1700 and current:
                    await view.cog.bot.log_activity(view.guild_id, prefix + current.rstrip(", ") + ".")
                    current = ""
                current += part
            if current:
                await view.cog.bot.log_activity(view.guild_id, prefix + current.rstrip(", ") + ".")


class BulkInterestView(discord.ui.View):
    def __init__(self, cog: "Games", owner_id: int, guild_id_value: int, page: int,
                 total: int, games: list[Game], selected_ids: set[int], query: str | None):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.guild_id = cog, owner_id, guild_id_value
        self.page, self.total, self.games, self.selected_ids, self.query = page, total, games, selected_ids, query
        if games:
            self.add_item(BulkInterestSelect(self))
        self.previous.disabled = page == 0
        self.next.disabled = (page + 1) * BULK_PAGE_SIZE >= total

    async def on_timeout(self) -> None:
        try:
            message = await self.message if self.message else None
            if message:
                await message.edit(view=None)
        except discord.HTTPException:
            pass

    @classmethod
    async def create(cls, cog: "Games", owner_id: int, guild_id_value: int, page: int,
                     query: str | None = None) -> "BulkInterestView":
        total = await cog.bot.db.game_count(guild_id_value, query)
        games = await cog.bot.db.list_games(guild_id_value, BULK_PAGE_SIZE, page * BULK_PAGE_SIZE, query)
        selected_ids = await cog.bot.db.interest_ids(guild_id_value, owner_id, [game.id for game in games])
        return cls(cog, owner_id, guild_id_value, page, total, games, selected_ids, query)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This menu belongs to someone else. Use `/game browse` to open your own.", ephemeral=True)
            return False
        return True

    def embed(self) -> discord.Embed:
        embed = discord.Embed(title="Bulk game interests", description="Choose every game you want to play. Your selections save when you submit the menu. Use the arrows to move through the catalogue.", color=discord.Color.blurple())
        embed.add_field(name="Games on this page", value="\n".join(game.name for game in self.games) or "No games found.", inline=False)
        embed.set_footer(text=f"Page {self.page + 1} • {self.total} game(s) in catalogue • {len(self.selected_ids)} selected on this page")
        return embed

    async def show_page(self, interaction: discord.Interaction, page: int):
        view = await BulkInterestView.create(self.cog, self.owner_id, self.guild_id, page, self.query)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button):
        games = await self.cog.bot.db.list_games(self.guild_id, PAGE_SIZE, 0, self.query)
        total = await self.cog.bot.db.game_count(self.guild_id, self.query)
        view = GameListView(self.cog, self.owner_id, 0, total, games, self.query)
        await interaction.response.edit_message(embed=view.listing_embed(games), view=view)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_page(interaction, max(0, self.page - 1))

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_page(interaction, self.page + 1)


class Games(commands.GroupCog, group_name="game", group_description="Browse games and find players"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def autocomplete_game(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        gid = guild_id(interaction)
        if gid is None:
            return []
        games = await self.bot.db.list_games(gid, limit=25, query=current or None)
        return [app_commands.Choice(name=g.name[:100], value=str(g.id)) for g in games]

    @app_commands.command(name="add", description="Add a game to this server's catalogue")
    @app_commands.describe(name="Game title", description="Optional short description", url="Optional official or store page URL")
    async def add(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 100], description: app_commands.Range[str, 1, 500] | None = None,
                  url: app_commands.Range[str, 1, 300] | None = None):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("Add games from a server channel.", ephemeral=True)
            return
        name = name.strip()
        if not normalize_name(name):
            await interaction.response.send_message("Enter a game title containing letters or numbers.", ephemeral=True)
            return
        if url:
            parsed_url = urlparse(url)
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                await interaction.response.send_message("The game URL must be a complete http or https link.", ephemeral=True)
                return
        existing = await self.bot.db.find_exact(gid, name)
        if existing:
            await interaction.response.send_message(f"**{existing.name}** is already in the catalogue. Use `/game interested` to join its player list.", ephemeral=True)
            return
        similar = await self.bot.db.similar_games(gid, name)
        if similar:
            suggestion = ", ".join(f"**{g.name}**" for g in similar[:3])
            await interaction.response.send_message(f"I found a similar title: {suggestion}. Search the catalogue and register interest if it is the same game. If it is different, run `/game add` again with a more specific title.", ephemeral=True)
            return
        game = await self.bot.db.add_game(
            gid, name, interaction.user.id, description=description, url=url
        )
        if game is None:
            await interaction.response.send_message("That title is already registered. Search the catalogue to find it.", ephemeral=True)
        else:
            await interaction.response.send_message(f"Added **{game.name}** to the catalogue. Use `/game interested` to register your interest.", ephemeral=True)
            await self.bot.log_activity(gid, f"New game added in <#{gid}>: **{game.name}** by <@{interaction.user.id}>.")

    @app_commands.command(name="browse", description="Browse the server's game catalogue")
    async def browse(self, interaction: discord.Interaction):
        await self._browse(interaction, None)

    @app_commands.command(name="search", description="Search the game catalogue")
    @app_commands.describe(query="Words in the title")
    async def search(self, interaction: discord.Interaction, query: app_commands.Range[str, 1, 100]):
        await self._browse(interaction, query)

    async def _browse(self, interaction: discord.Interaction, query: str | None):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("Browse games from a server channel.", ephemeral=True)
            return
        total = await self.bot.db.game_count(gid, query)
        games = await self.bot.db.list_games(gid, PAGE_SIZE, 0, query)
        view = GameListView(self, interaction.user.id, 0, total, games, query)
        await interaction.response.send_message(embed=view.listing_embed(games), view=view, ephemeral=True)

    @app_commands.command(name="info", description="Show details and interested players for a game")
    @app_commands.autocomplete(game_id=autocomplete_game)
    async def info(self, interaction: discord.Interaction, game_id: str):
        await self._show_info(interaction, game_id)

    @app_commands.command(name="interested", description="Register your interest in a game")
    @app_commands.autocomplete(game_id=autocomplete_game)
    async def interested(self, interaction: discord.Interaction, game_id: str):
        await self._set_interest(interaction, game_id, True)

    @app_commands.command(name="uninterested", description="Remove your interest in a game")
    @app_commands.autocomplete(game_id=autocomplete_game)
    async def uninterested(self, interaction: discord.Interaction, game_id: str):
        await self._set_interest(interaction, game_id, False)

    async def _set_interest(self, interaction: discord.Interaction, value: str, interested: bool):
        gid = guild_id(interaction)
        try:
            game_id = int(value)
        except ValueError:
            game_id = -1
        game = await self.bot.db.get_game(gid, game_id) if gid else None
        if game is None:
            await interaction.response.send_message("I couldn't find that game in this server's catalogue. Try `/game browse`.", ephemeral=True)
            return
        changed = await self.bot.db.set_interest(gid, game_id, interaction.user.id, interested)
        state = "added you to" if interested else "removed you from"
        if not changed:
            state = "already has you on" if interested else "doesn't have you on"
        await interaction.response.send_message(f"{state} **{game.name}**'s interested player list.", ephemeral=True)
        if interested and changed:
            await self.bot.log_activity(gid, f"Interest added in <#{gid}>: <@{interaction.user.id}> is interested in **{game.name}**.")

    async def _show_info(self, interaction: discord.Interaction, value: str):
        gid = guild_id(interaction)
        try:
            game_id = int(value)
        except ValueError:
            game_id = -1
        game = await self.bot.db.get_game(gid, game_id) if gid else None
        if game is None:
            await interaction.response.send_message("I couldn't find that game in this server's catalogue. Try `/game browse`.", ephemeral=True)
            return
        mine = await self.bot.db.has_interest(gid, game_id, interaction.user.id)
        users = await self.bot.db.interested_users(gid, game_id)
        embed = game_embed(game, mine)
        embed.add_field(name="Interested players", value=("\n".join(f"<@{uid}>" for uid in users[:20]) or "No one yet") + (f"\n…and {len(users)-20} more" if len(users) > 20 else ""), inline=False)
        await interaction.response.send_message(embed=embed, view=GameDetailView(self, game_id, interaction.user.id), ephemeral=True)

    @app_commands.command(name="interests", description="List games you are interested in")
    async def interests(self, interaction: discord.Interaction):
        gid = guild_id(interaction)
        if gid is None:
            await interaction.response.send_message("Run this command in a server.", ephemeral=True)
            return
        games = await self.bot.db.user_games(gid, interaction.user.id)
        embed = discord.Embed(title="Your interested games", description="\n".join(f"**{g.name}** · {g.interested_count} interested" for g in games) or "You haven't registered interest in any games yet.", color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="players", description="List members interested in a game")
    @app_commands.autocomplete(game_id=autocomplete_game)
    async def players(self, interaction: discord.Interaction, game_id: str):
        gid = guild_id(interaction)
        try:
            selected = int(game_id)
        except ValueError:
            selected = -1
        game = await self.bot.db.get_game(gid, selected) if gid else None
        if game is None:
            await interaction.response.send_message("I couldn't find that game in this server's catalogue.", ephemeral=True)
            return
        users = await self.bot.db.interested_users(gid, selected)
        embed = discord.Embed(title=f"Players for {game.name}", description="\n".join(f"<@{uid}>" for uid in users[:50]) or "No one has registered interest yet.", color=discord.Color.blurple())
        if len(users) > 50:
            embed.set_footer(text=f"Showing 50 of {len(users)} players")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="ping", description="Notify everyone interested in a game")
    @app_commands.describe(game_id="Game whose interested members to notify")
    @app_commands.autocomplete(game_id=autocomplete_game)
    async def ping_interested(self, interaction: discord.Interaction, game_id: str):
        gid = guild_id(interaction)
        try:
            selected = int(game_id)
        except ValueError:
            selected = -1
        game = await self.bot.db.get_game(gid, selected) if gid else None
        if game is None:
            await interaction.response.send_message("I couldn't find that game in this server's catalogue.", ephemeral=True)
            return
        users = await self.bot.db.interested_users(gid, selected)
        if not users:
            await interaction.response.send_message(f"No one has registered interest in **{game.name}** yet.", ephemeral=True)
            return
        if interaction.channel is None:
            await interaction.response.send_message("I couldn't access this channel to post the notification.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        batches = [users[index:index + 50] for index in range(0, len(users), 50)]
        try:
            for index, batch in enumerate(batches, start=1):
                prefix = f"Interested players for **{game.name}** ({index}/{len(batches)}):\n"
                mentions = " ".join(f"<@{user_id}>" for user_id in batch)
                allowed = discord.AllowedMentions(
                    everyone=False, roles=False,
                    users=[discord.Object(id=user_id) for user_id in batch],
                    replied_user=False,
                )
                await interaction.channel.send(prefix + mentions, allowed_mentions=allowed)
        except discord.Forbidden:
            await interaction.followup.send("I don't have permission to post or mention the interested members in this channel.", ephemeral=True)
            return
        await interaction.followup.send(f"Notified {len(users)} member(s) interested in **{game.name}**.", ephemeral=True)

    @app_commands.command(name="remove", description="Remove a game you created or administer this server")
    @app_commands.autocomplete(game_id=autocomplete_game)
    async def remove(self, interaction: discord.Interaction, game_id: str):
        gid = guild_id(interaction)
        try:
            selected = int(game_id)
        except ValueError:
            selected = -1
        game = await self.bot.db.get_game(gid, selected) if gid else None
        if game is None:
            await interaction.response.send_message("I couldn't find that game in this server's catalogue.", ephemeral=True)
            return
        is_admin = isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator
        if game.created_by != interaction.user.id and not is_admin:
            await interaction.response.send_message("Only the member who added this game or a server administrator can remove it.", ephemeral=True)
            return
        await self.bot.db.remove_game(gid, selected)
        await interaction.response.send_message(f"Removed **{game.name}** and its interest registrations.", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(Games(bot))
