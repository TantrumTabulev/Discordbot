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
    lan_channel_id: int | None = None
    activity_log_channel_id: int | None = None
    activity_logging_enabled: bool = False

    @classmethod
    def from_env(cls) -> "Config":
        token = os.environ.get("DISCORD_TOKEN", "").strip()
        if not token:
            raise RuntimeError("DISCORD_TOKEN is required. Set it in your environment or .env file.")
        guild_id = os.environ.get("DEV_GUILD_ID", "").strip()
        lan_channel_id = os.environ.get("LAN_CHANNEL_ID", "").strip()
        activity_log_channel_id = os.environ.get("ACTIVITY_LOG_CHANNEL_ID", "").strip()
        activity_logging_enabled = os.environ.get("ACTIVITY_LOG_ENABLED", "false").strip().casefold() in {
            "1", "true", "yes", "on"
        }
        return cls(
            token=token,
            database_path=Path(os.environ.get("DATABASE_PATH", "data/games.sqlite3")),
            guild_id=int(guild_id) if guild_id else None,
            lan_channel_id=int(lan_channel_id) if lan_channel_id else None,
            activity_log_channel_id=int(activity_log_channel_id) if activity_log_channel_id else None,
            activity_logging_enabled=activity_logging_enabled,
        )
