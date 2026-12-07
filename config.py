"""Environment based configuration for the bot."""

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv


load_dotenv()


@dataclass(frozen=True)
class Config:
    token: str
    database_path: Path
    guild_id: int | None = None

    @classmethod
    def from_env(cls) -> "Config":
        token = os.environ.get("DISCORD_TOKEN", "").strip()
        if not token:
            raise RuntimeError("DISCORD_TOKEN is required. Set it in your environment or .env file.")
        guild_id = os.environ.get("DEV_GUILD_ID", "").strip()
        return cls(
            token=token,
            database_path=Path(os.environ.get("DATABASE_PATH", "data/games.sqlite3")),
            guild_id=int(guild_id) if guild_id else None,
        )
