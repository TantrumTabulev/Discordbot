"""LAN planning commands and persistent event controls."""

from __future__ import annotations

from collections import Counter

import discord
from discord import app_commands
from discord.ext import commands

from database import Game, LanEvent

CATALOGUE_PAGE_SIZE = 25


def event_embed(event: LanEvent) -> discord.Embed:
    embed = discord.Embed(
        title=f"LAN event #{event.id}",
        description="Register to attend and add game nominations with the buttons below.",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Time", value=event.event_time, inline=True)
    embed.add_field(name="Place", value=event.place, inline=True)
    embed.add_field(name="Attending", value=str(event.attendee_count), inline=True)
    embed.set_footer(text=f"Created by Discord user {event.created_by}")
    return embed


def event_details_embed(event: LanEvent, attendees: list[int], nominations: list[tuple[int, Game]]) -> discord.Embed:
    embed = event_embed(event)
    embed.description = "Attendees and the games nominated for this LAN."
    embed.add_field(
        name="Attendees",
        value="\n".join(f"<@{user_id}>" for user_id in attendees[:20]) or "No one has registered yet.",
        inline=False,
    )
    games_by_id = {game.id: game for _, game in nominations}
    votes = Counter(game.id for _, game in nominations)
    ranked_games = sorted(votes, key=lambda game_id: (-votes[game_id], games_by_id[game_id].name.casefold()))
    nomination_lines = [
        f"**{games_by_id[game_id].name}** — {votes[game_id]} vote(s)"
        for game_id in ranked_games[:20]
    ]
    embed.add_field(
        name="Game nominations",
        value="\n".join(nomination_lines) or "No games have been nominated yet.",
        inline=False,
    )
    if len(attendees) > 20 or len(ranked_games) > 20:
        embed.set_footer(text=f"Showing {min(len(attendees), 20)} attendees and {min(len(ranked_games), 20)} nominated games")
    return embed


class NominationPromptView(discord.ui.View):
    def __init__(self, cog: "LAN", guild_id: int, event_id: int, owner_id: int):
        super().__init__(timeout=300)
        self.cog, self.guild_id, self.event_id, self.owner_id = cog, guild_id, event_id, owner_id

    async def on_timeout(self) -> None:
        try:
            message = await self.message if self.message else None
            if message:
                await message.edit(view=None)
        except discord.HTTPException:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This nomination menu belongs to someone else.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Add all my game interests", style=discord.ButtonStyle.success)
    async def all_interests(self, interaction: discord.Interaction, button: discord.ui.Button):
        added = await self.cog.bot.db.nominate_all_interests(self.guild_id, self.event_id, self.owner_id)
        nominations = await self.cog.bot.db.lan_nomination_ids(self.guild_id, self.event_id, self.owner_id)
        await interaction.response.edit_message(
            content=f"Added {added} new nomination(s). You now have {len(nominations)} game nomination(s) for this LAN.",
            view=None,
        )

    @discord.ui.button(label="Choose games to nominate", style=discord.ButtonStyle.primary)
    async def choose_games(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.bot.db.prepare_lan_nominations(self.guild_id, self.event_id, self.owner_id)
        view = await NominationPickerView.create(self.cog, self.guild_id, self.event_id, self.owner_id, 0)
        await interaction.response.edit_message(
            content="Your current nominations are checked. Choose or uncheck games; each selection saves immediately.",
            embed=view.embed(), view=view,
        )

    @discord.ui.button(label="Skip for now", style=discord.ButtonStyle.secondary)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="You are registered for the LAN. You can add or edit nominations later from its event message.", view=None)


class NominationSelect(discord.ui.Select):
    def __init__(self, view: "NominationPickerView"):
        options = [
            discord.SelectOption(
                label=game.name[:100], value=str(game.id),
                description=f"{game.interested_count} interested in the master catalogue"[:100],
                default=game.id in view.selected_ids,
            )
            for game in view.games
        ]
        super().__init__(placeholder="Select games to nominate", options=options,
                         min_values=0, max_values=max(1, len(options)))
        self.picker_view = view

    async def callback(self, interaction: discord.Interaction):
        view = self.picker_view
        selected_ids = {int(value) for value in self.values}
        await view.cog.bot.db.update_lan_nominations(
            view.guild_id, view.event_id, view.owner_id,
            [game.id for game in view.games], selected_ids,
        )
        refreshed = await NominationPickerView.create(
            view.cog, view.guild_id, view.event_id, view.owner_id, view.page
        )
        await interaction.response.edit_message(embed=refreshed.embed(), view=refreshed)


class NominationPickerView(discord.ui.View):
    def __init__(self, cog: "LAN", guild_id: int, event_id: int, owner_id: int,
                 page: int, total: int, games: list[Game], selected_ids: set[int]):
        super().__init__(timeout=300)
        self.cog, self.guild_id, self.event_id, self.owner_id = cog, guild_id, event_id, owner_id
        self.page, self.total, self.games, self.selected_ids = page, total, games, selected_ids
        if games:
            self.add_item(NominationSelect(self))
        self.previous.disabled = page == 0
        self.next.disabled = (page + 1) * CATALOGUE_PAGE_SIZE >= total

    async def on_timeout(self) -> None:
        try:
            message = await self.message if self.message else None
            if message:
                await message.edit(view=None)
        except discord.HTTPException:
            pass

    @classmethod
    async def create(cls, cog: "LAN", guild_id: int, event_id: int, owner_id: int,
                     page: int) -> "NominationPickerView":
        total = await cog.bot.db.game_count(guild_id)
        games = await cog.bot.db.list_games(guild_id, CATALOGUE_PAGE_SIZE, page * CATALOGUE_PAGE_SIZE)
        selected_ids = await cog.bot.db.lan_nomination_ids(guild_id, event_id, owner_id)
        return cls(cog, guild_id, event_id, owner_id, page, total, games, selected_ids)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This nomination menu belongs to someone else.", ephemeral=True)
            return False
        return True

    def embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="Curate LAN game nominations",
            description="Select any games from this server's master catalogue. Games outside your personal interests can also be nominated.",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Games on this page", value="\n".join(game.name for game in self.games) or "No games in the catalogue yet.", inline=False)
        embed.set_footer(text=f"Page {self.page + 1} • {self.total} game(s) • {len(self.selected_ids)} nomination(s) total")
        return embed

    async def show_page(self, interaction: discord.Interaction, page: int):
        view = await NominationPickerView.create(self.cog, self.guild_id, self.event_id, self.owner_id, page)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    @discord.ui.button(label="Done", style=discord.ButtonStyle.success)
    async def done(self, interaction: discord.Interaction, button: discord.ui.Button):
        ids = await self.cog.bot.db.lan_nomination_ids(self.guild_id, self.event_id, self.owner_id)
        await interaction.response.edit_message(content=f"Saved. You have {len(ids)} game nomination(s) for this LAN.", embed=None, view=None)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_page(interaction, max(0, self.page - 1))

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_page(interaction, self.page + 1)


class EventAttendButton(discord.ui.Button):
    def __init__(self, cog: "LAN", event_id: int):
        super().__init__(
            label="Attend / manage nominations", style=discord.ButtonStyle.success,
            custom_id=f"lan:attend:{event_id}",
        )
        self.cog, self.event_id = cog, event_id

    async def callback(self, interaction: discord.Interaction):
        gid = interaction.guild_id
        event = await self.cog.bot.db.get_lan_event(gid, self.event_id) if gid else None
        if event is None:
            await interaction.response.send_message("This LAN event is no longer available.", ephemeral=True)
            return
        registered = await self.cog.bot.db.register_lan_attendee(gid, self.event_id, interaction.user.id)
        prompt = "You're registered. Choose your game nominations now, or come back to this button later."
        if not registered:
            prompt = "You're already registered. You can add or update your nominations here."
        await interaction.response.send_message(
            prompt, view=NominationPromptView(self.cog, gid, self.event_id, interaction.user.id), ephemeral=True,
        )
        try:
            updated_event = await self.cog.bot.db.get_lan_event(gid, self.event_id)
            await interaction.message.edit(embed=event_embed(updated_event))
        except discord.HTTPException:
            pass


class EventDetailsButton(discord.ui.Button):
    def __init__(self, cog: "LAN", event_id: int):
        super().__init__(
            label="Attendees and nominations", style=discord.ButtonStyle.secondary,
            custom_id=f"lan:details:{event_id}",
        )
        self.cog, self.event_id = cog, event_id

    async def callback(self, interaction: discord.Interaction):
        gid = interaction.guild_id
        event = await self.cog.bot.db.get_lan_event(gid, self.event_id) if gid else None
        if event is None:
            await interaction.response.send_message("This LAN event is no longer available.", ephemeral=True)
            return
        attendees = await self.cog.bot.db.lan_attendees(gid, self.event_id)
        nominations = await self.cog.bot.db.lan_nominations(gid, self.event_id)
        await interaction.response.send_message(
            embed=event_details_embed(event, attendees, nominations), ephemeral=True,
        )


class LanEventView(discord.ui.View):
    def __init__(self, cog: "LAN", event_id: int):
        super().__init__(timeout=None)
        self.add_item(EventAttendButton(cog, event_id))
        self.add_item(EventDetailsButton(cog, event_id))


class LAN(commands.GroupCog, group_name="lan", group_description="Plan LAN events"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def restore_views(self) -> None:
        for event in await self.bot.db.lan_events_with_messages():
            self.bot.add_view(LanEventView(self, event.id), message_id=event.message_id)

    @app_commands.command(name="create", description="Create a LAN event in the configured planning channel")
    @app_commands.describe(time="When the LAN will happen", place="Where the LAN will happen")
    async def create(self, interaction: discord.Interaction,
                     time: app_commands.Range[str, 1, 100],
                     place: app_commands.Range[str, 1, 150]):
        channel_id = self.bot.config.lan_channel_id
        if channel_id is None:
            await interaction.response.send_message("LAN planning is not configured. Set `LAN_CHANNEL_ID` first.", ephemeral=True)
            return
        if interaction.guild_id is None or interaction.channel_id != channel_id:
            await interaction.response.send_message(f"Create LAN events in <#{channel_id}>.", ephemeral=True)
            return
        event_time, event_place = time.strip(), place.strip()
        if not event_time or not event_place:
            await interaction.response.send_message("Both time and place are required.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        event = await self.bot.db.create_lan_event(interaction.guild_id, interaction.user.id, event_time, event_place)
        try:
            message = await interaction.channel.send(embed=event_embed(event), view=LanEventView(self, event.id))
        except (discord.Forbidden, discord.HTTPException):
            await self.bot.db.delete_lan_event(interaction.guild_id, event.id)
            await interaction.followup.send("I couldn't post the LAN event. Check that I can send messages and embeds in the planning channel.", ephemeral=True)
            return
        await self.bot.db.set_lan_event_message(interaction.guild_id, event.id, message.id)
        await interaction.followup.send(f"LAN event created: {message.jump_url}", ephemeral=True)

    @app_commands.command(name="list", description="List recent LAN events")
    async def list_events(self, interaction: discord.Interaction):
        if interaction.guild_id is None:
            await interaction.response.send_message("Run this command in a server.", ephemeral=True)
            return
        events = await self.bot.db.list_lan_events(interaction.guild_id, limit=10)
        embed = discord.Embed(title="Recent LAN events", color=discord.Color.blurple())
        if events:
            for event in events:
                embed.add_field(
                    name=f"LAN event #{event.id} · {event.attendee_count} attending",
                    value=f"**Time:** {event.event_time}\n**Place:** {event.place}", inline=False,
                )
        else:
            embed.description = "No LAN events have been created yet."
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def event_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        if interaction.guild_id is None:
            return []
        events = await self.bot.db.list_lan_events(interaction.guild_id, limit=25)
        filtered = [event for event in events if current.casefold() in str(event.id) or current.casefold() in event.event_time.casefold()]
        return [
            app_commands.Choice(
                name=f"#{event.id} · {event.event_time} · {event.place}"[:100], value=str(event.id),
            )
            for event in filtered[:25]
        ]

    @app_commands.command(name="nominate", description="Add or edit your nominations for a LAN event")
    @app_commands.autocomplete(event_id=event_autocomplete)
    async def nominate(self, interaction: discord.Interaction, event_id: str):
        gid = interaction.guild_id
        try:
            selected = int(event_id)
        except ValueError:
            selected = -1
        event = await self.bot.db.get_lan_event(gid, selected) if gid else None
        if event is None:
            await interaction.response.send_message("I couldn't find that LAN event in this server.", ephemeral=True)
            return
        if not await self.bot.db.is_lan_attendee(gid, selected, interaction.user.id):
            await interaction.response.send_message("Register as an attendee from the event message before nominating games.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Manage your game nominations. You can return to this command or event button later.",
            view=NominationPromptView(self, gid, selected, interaction.user.id), ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(LAN(bot))
