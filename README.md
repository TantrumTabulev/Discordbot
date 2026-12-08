# Discord Game Registry

A self-hosted Discord bot where server members can add games, register interest, and find other players. The catalogue and interests are stored in SQLite and scoped by Discord server.

## Requirements

- Python 3.12 or newer
- A Discord application and bot token

## Discord setup

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications), add a bot, and copy its token into `.env` as `DISCORD_TOKEN`.
2. Invite it to your server with the `bot` and `applications.commands` scopes. It needs no privileged gateway intents and no special channel permissions beyond viewing and sending messages and using application commands.
3. Copy `.env.example` to `.env`. Set `DEV_GUILD_ID` to your server ID during development for faster command updates. Leave it empty for global command registration.

## Run with Python

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set DISCORD_TOKEN (and optionally DEV_GUILD_ID)
python bot.py
```

On macOS or Linux, create and activate the environment with `python3.12 -m venv .venv` and `source .venv/bin/activate`.

## Run with Docker

Create `.env` with `DISCORD_TOKEN` (and optionally `DEV_GUILD_ID`), then run:

```sh
docker compose up --build -d
```

The Compose file persists the SQLite database under `./data`.

## LAN planning and activity logs

Set `LAN_CHANNEL_ID` in `.env` to the text channel where LAN planning should happen. Use `/lan create` in that channel and provide the event time and place. The bot posts a persistent event message with attendance and details buttons. Attendees can nominate all of their registered game interests, curate nominations from the full game catalogue, or skip and return later. The event message's **Attend / manage nominations** button and `/lan nominate` both reopen nomination management. `/lan list` shows recent events.

To log new games and added game interests, set `ACTIVITY_LOG_CHANNEL_ID` and `ACTIVITY_LOG_ENABLED=true`. Logging is disabled by default. Interest removals and LAN nominations are not sent to this log.

## Commands

- `/game add` — add a game with an optional description and URL.
- `/game browse` and `/game search` — view the catalogue in one list or search titles.
- `/game info` — show game details and interested members.
- `/game interested` and `/game uninterested` — change your registration.
- `/game interests` — list your registered games.
- `/game players` — list members interested in a game.
- `/game ping` — post a notification that mentions everyone registered as interested in a game.
- `/game remove` — remove a game you created; administrators can remove any game.
- `/lan create` — create an event in `LAN_CHANNEL_ID` with its time and place.
- `/lan list` — list recent LAN events.
- `/lan nominate` — reopen nomination management for an event you attend.
- `/help` — explain the game registry and LAN workflows.

Browse results and details are private to the person who opened them. Browse shows the catalogue as one list, and game details include a **Back to list** button. Discord select menus allow at most 25 choices, so the browse picker offers the first 25 titles; use search or game autocomplete for other titles. Bulk interest selection is paginated to cover the full catalogue. Supplied game URLs are included as plain links in the detail message so Discord can show its native preview where supported. Existing databases are migrated in place to add the optional URL column and LAN planning tables.

## Tests

```sh
python -m unittest discover -v
```

## Notes

Each server has its own catalogue and player registrations. Removing a game also removes its interest records. LAN event times are stored as supplied by the creator; the bot does not parse time zones or send reminders. It does not fetch external game metadata.
