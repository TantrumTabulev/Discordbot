"""Async, guild-scoped SQLite persistence for the game registry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re

import aiosqlite


@dataclass(frozen=True)
class Game:
    id: int
    guild_id: int
    name: str
    normalized_name: str
    description: str | None
    genre: str | None
    platform: str | None
    max_players: int | None
    created_by: int
    created_at: str
    interested_count: int = 0
    url: str | None = None


def _game(row: aiosqlite.Row) -> Game:
    values = dict(row)
    values.setdefault("interested_count", 0)
    return Game(**values)


def normalize_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.connection: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(self.path)
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute("PRAGMA foreign_keys = ON")
        await self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                url TEXT,
                description TEXT,
                genre TEXT,
                platform TEXT,
                max_players INTEGER CHECK (max_players IS NULL OR max_players > 0),
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (guild_id, normalized_name)
            );
            CREATE TABLE IF NOT EXISTS interests (
                guild_id INTEGER NOT NULL,
                game_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, game_id, user_id),
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_games_guild_name ON games(guild_id, name COLLATE NOCASE);
            CREATE INDEX IF NOT EXISTS idx_interests_game ON interests(guild_id, game_id);
            CREATE INDEX IF NOT EXISTS idx_interests_user ON interests(guild_id, user_id);
        """)
        # Existing self-hosted databases predate the optional game URL field.
        # Add it in place so deployments keep their catalogue and interests.
        cursor = await self.connection.execute("PRAGMA table_info(games)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "url" not in columns:
            await self.connection.execute("ALTER TABLE games ADD COLUMN url TEXT")
        await self.connection.commit()

    async def close(self) -> None:
        if self.connection:
            await self.connection.close()
            self.connection = None

    def _db(self) -> aiosqlite.Connection:
        if self.connection is None:
            raise RuntimeError("Database is not open")
        return self.connection

    async def add_game(self, guild_id: int, name: str, created_by: int, description: str | None = None,
                       url: str | None = None, max_players: int | None = None) -> Game | None:
        normalized = normalize_name(name)
        if not normalized:
            return None
        now = datetime.now(timezone.utc).isoformat()
        db = self._db()
        try:
            cursor = await db.execute("""INSERT INTO games
                (guild_id, name, normalized_name, url, description, max_players, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (guild_id, name.strip(), normalized, url, description, max_players, created_by, now))
            await db.commit()
        except aiosqlite.IntegrityError:
            return None
        return await self.get_game(guild_id, cursor.lastrowid)

    async def get_game(self, guild_id: int, game_id: int) -> Game | None:
        cursor = await self._db().execute("""SELECT g.*, COUNT(i.user_id) AS interested_count
            FROM games g LEFT JOIN interests i ON i.guild_id=g.guild_id AND i.game_id=g.id
            WHERE g.guild_id=? AND g.id=? GROUP BY g.id""", (guild_id, game_id))
        row = await cursor.fetchone()
        return _game(row) if row else None

    async def find_exact(self, guild_id: int, name: str) -> Game | None:
        cursor = await self._db().execute("SELECT * FROM games WHERE guild_id=? AND normalized_name=?",
                                          (guild_id, normalize_name(name)))
        row = await cursor.fetchone()
        return _game(row) if row else None

    async def similar_games(self, guild_id: int, name: str, limit: int = 5) -> list[Game]:
        normalized = normalize_name(name)
        cursor = await self._db().execute("SELECT * FROM games WHERE guild_id=? ORDER BY name COLLATE NOCASE", (guild_id,))
        rows = await cursor.fetchall()
        # Exact token containment catches common title variants without another dependency.
        tokens = set(normalized.split())
        scored = []
        for row in rows:
            other = normalize_name(row["name"])
            other_tokens = set(other.split())
            overlap = len(tokens & other_tokens) / max(1, len(tokens | other_tokens))
            if normalized in other or other in normalized or overlap >= 0.6:
                scored.append((overlap, _game(row)))
        return [g for _, g in sorted(scored, key=lambda pair: pair[0], reverse=True)[:limit]]

    async def list_games(self, guild_id: int, limit: int = 100, offset: int = 0, query: str | None = None) -> list[Game]:
        db = self._db()
        if query:
            cursor = await db.execute("""SELECT g.*, COUNT(i.user_id) AS interested_count FROM games g
                LEFT JOIN interests i ON i.guild_id=g.guild_id AND i.game_id=g.id
                WHERE g.guild_id=? AND g.name LIKE ? COLLATE NOCASE GROUP BY g.id ORDER BY g.name COLLATE NOCASE LIMIT ? OFFSET ?""",
                (guild_id, f"%{query}%", limit, offset))
        else:
            cursor = await db.execute("""SELECT g.*, COUNT(i.user_id) AS interested_count FROM games g
                LEFT JOIN interests i ON i.guild_id=g.guild_id AND i.game_id=g.id
                WHERE g.guild_id=? GROUP BY g.id ORDER BY g.name COLLATE NOCASE LIMIT ? OFFSET ?""",
                (guild_id, limit, offset))
        return [_game(row) for row in await cursor.fetchall()]

    async def game_count(self, guild_id: int, query: str | None = None) -> int:
        if query:
            cursor = await self._db().execute("SELECT COUNT(*) FROM games WHERE guild_id=? AND name LIKE ? COLLATE NOCASE", (guild_id, f"%{query}%"))
        else:
            cursor = await self._db().execute("SELECT COUNT(*) FROM games WHERE guild_id=?", (guild_id,))
        return (await cursor.fetchone())[0]

    async def remove_game(self, guild_id: int, game_id: int) -> bool:
        cursor = await self._db().execute("DELETE FROM games WHERE guild_id=? AND id=?", (guild_id, game_id))
        await self._db().commit()
        return cursor.rowcount > 0

    async def set_interest(self, guild_id: int, game_id: int, user_id: int, interested: bool) -> bool:
        db = self._db()
        if interested:
            cursor = await db.execute("INSERT OR IGNORE INTO interests VALUES (?, ?, ?, ?)",
                                      (guild_id, game_id, user_id, datetime.now(timezone.utc).isoformat()))
        else:
            cursor = await db.execute("DELETE FROM interests WHERE guild_id=? AND game_id=? AND user_id=?",
                                      (guild_id, game_id, user_id))
        await db.commit()
        return cursor.rowcount > 0

    async def has_interest(self, guild_id: int, game_id: int, user_id: int) -> bool:
        cursor = await self._db().execute("SELECT 1 FROM interests WHERE guild_id=? AND game_id=? AND user_id=?",
                                          (guild_id, game_id, user_id))
        return await cursor.fetchone() is not None

    async def interested_users(self, guild_id: int, game_id: int) -> list[int]:
        cursor = await self._db().execute("SELECT user_id FROM interests WHERE guild_id=? AND game_id=? ORDER BY created_at",
                                          (guild_id, game_id))
        return [row[0] for row in await cursor.fetchall()]

    async def user_games(self, guild_id: int, user_id: int) -> list[Game]:
        cursor = await self._db().execute("""SELECT g.*, (SELECT COUNT(*) FROM interests i2 WHERE i2.guild_id=g.guild_id AND i2.game_id=g.id) AS interested_count
            FROM games g JOIN interests i ON i.guild_id=g.guild_id AND i.game_id=g.id
            WHERE i.guild_id=? AND i.user_id=? ORDER BY g.name COLLATE NOCASE""", (guild_id, user_id))
        return [_game(row) for row in await cursor.fetchall()]
