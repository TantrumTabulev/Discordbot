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

## Commands

- `/game add` — add a game with an optional description, URL, and player limit.
- `/game browse` and `/game search` — browse a paginated catalogue or search titles.
- `/game info` — show game details and interested members.
- `/game interested` and `/game uninterested` — change your registration.
- `/game interests` — list your registered games.
- `/game players` — list members interested in a game.
- `/game remove` — remove a game you created; administrators can remove any game.

Browse results and details are private to the person who opened them, with interactive game selection, paging, and interest controls. Game autocomplete is available for commands that select an existing title. Games with matching normalized titles are prevented; similar title suggestions are shown when adding. Existing databases are migrated in place to add the optional URL column.

## Tests

```sh
python -m unittest discover -v
```

## Notes

Each server has its own catalogue and player registrations. Removing a game also removes its interest records. The MVP does not schedule sessions, manage LAN events, send notifications, or fetch external game metadata.
