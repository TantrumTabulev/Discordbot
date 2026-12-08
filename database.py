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


@dataclass(frozen=True)
class LanEvent:
    id: int
    guild_id: int
    created_by: int
    event_time: str
    place: str
    created_at: str
    message_id: int | None = None
    attendee_count: int = 0


def _game(row: aiosqlite.Row) -> Game:
    values = dict(row)
    values.setdefault("interested_count", 0)
    return Game(**values)


def _lan_event(row: aiosqlite.Row) -> LanEvent:
    values = dict(row)
    values.setdefault("attendee_count", 0)
    return LanEvent(**values)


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
            CREATE TABLE IF NOT EXISTS lan_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                created_by INTEGER NOT NULL,
                event_time TEXT NOT NULL,
                place TEXT NOT NULL,
                created_at TEXT NOT NULL,
                message_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS lan_attendees (
                guild_id INTEGER NOT NULL,
                event_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                registered_at TEXT NOT NULL,
                nominations_initialized INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, event_id, user_id),
                FOREIGN KEY (event_id) REFERENCES lan_events(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS lan_nominations (
                guild_id INTEGER NOT NULL,
                event_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                game_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, event_id, user_id, game_id),
                FOREIGN KEY (event_id) REFERENCES lan_events(id) ON DELETE CASCADE,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_games_guild_name ON games(guild_id, name COLLATE NOCASE);
            CREATE INDEX IF NOT EXISTS idx_interests_game ON interests(guild_id, game_id);
            CREATE INDEX IF NOT EXISTS idx_interests_user ON interests(guild_id, user_id);
            CREATE INDEX IF NOT EXISTS idx_lan_events_guild ON lan_events(guild_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_lan_nominations_event ON lan_nominations(guild_id, event_id, game_id);
        """)
        # Existing self-hosted databases predate the optional game URL field.
        # Add it in place so deployments keep their catalogue and interests.
        cursor = await self.connection.execute("PRAGMA table_info(games)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "url" not in columns:
            await self.connection.execute("ALTER TABLE games ADD COLUMN url TEXT")
        attendee_cursor = await self.connection.execute("PRAGMA table_info(lan_attendees)")
        attendee_columns = {row["name"] for row in await attendee_cursor.fetchall()}
        if "nominations_initialized" not in attendee_columns:
            await self.connection.execute(
                "ALTER TABLE lan_attendees ADD COLUMN nominations_initialized INTEGER NOT NULL DEFAULT 0"
            )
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
                       url: str | None = None) -> Game | None:
        normalized = normalize_name(name)
        if not normalized:
            return None
        now = datetime.now(timezone.utc).isoformat()
        db = self._db()
        try:
            cursor = await db.execute("""INSERT INTO games
                (guild_id, name, normalized_name, url, description, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (guild_id, name.strip(), normalized, url, description, created_by, now))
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

    async def interest_ids(self, guild_id: int, user_id: int, game_ids: list[int]) -> set[int]:
        if not game_ids:
            return set()
        placeholders = ",".join("?" for _ in game_ids)
        cursor = await self._db().execute(
            f"SELECT game_id FROM interests WHERE guild_id=? AND user_id=? AND game_id IN ({placeholders})",
            (guild_id, user_id, *game_ids),
        )
        return {row[0] for row in await cursor.fetchall()}

    async def set_page_interests(self, guild_id: int, user_id: int, game_ids: list[int],
                                 selected_ids: set[int]) -> list[int]:
        db = self._db()
        existing_ids = await self.interest_ids(guild_id, user_id, game_ids)
        added_ids = sorted((selected_ids & set(game_ids)) - existing_ids)
        now = datetime.now(timezone.utc).isoformat()
        for game_id in game_ids:
            if game_id in selected_ids:
                await db.execute("INSERT OR IGNORE INTO interests VALUES (?, ?, ?, ?)",
                                 (guild_id, game_id, user_id, now))
            else:
                await db.execute("DELETE FROM interests WHERE guild_id=? AND game_id=? AND user_id=?",
                                 (guild_id, game_id, user_id))
        await db.commit()
        return added_ids

    async def create_lan_event(self, guild_id: int, created_by: int, event_time: str, place: str) -> LanEvent:
        db = self._db()
        created_at = datetime.now(timezone.utc).isoformat()
        cursor = await db.execute(
            "INSERT INTO lan_events (guild_id, created_by, event_time, place, created_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, created_by, event_time.strip(), place.strip(), created_at),
        )
        await db.commit()
        return await self.get_lan_event(guild_id, cursor.lastrowid)

    async def get_lan_event(self, guild_id: int, event_id: int) -> LanEvent | None:
        cursor = await self._db().execute("""SELECT e.*, COUNT(a.user_id) AS attendee_count
            FROM lan_events e LEFT JOIN lan_attendees a
                ON a.guild_id=e.guild_id AND a.event_id=e.id
            WHERE e.guild_id=? AND e.id=? GROUP BY e.id""", (guild_id, event_id))
        row = await cursor.fetchone()
        return _lan_event(row) if row else None

    async def list_lan_events(self, guild_id: int, limit: int = 25) -> list[LanEvent]:
        cursor = await self._db().execute("""SELECT e.*, COUNT(a.user_id) AS attendee_count
            FROM lan_events e LEFT JOIN lan_attendees a
                ON a.guild_id=e.guild_id AND a.event_id=e.id
            WHERE e.guild_id=? GROUP BY e.id ORDER BY e.id DESC LIMIT ?""", (guild_id, limit))
        return [_lan_event(row) for row in await cursor.fetchall()]

    async def lan_events_with_messages(self) -> list[LanEvent]:
        cursor = await self._db().execute("""SELECT e.*, COUNT(a.user_id) AS attendee_count
            FROM lan_events e LEFT JOIN lan_attendees a
                ON a.guild_id=e.guild_id AND a.event_id=e.id
            WHERE e.message_id IS NOT NULL GROUP BY e.id ORDER BY e.id""")
        return [_lan_event(row) for row in await cursor.fetchall()]

    async def set_lan_event_message(self, guild_id: int, event_id: int, message_id: int) -> None:
        await self._db().execute("UPDATE lan_events SET message_id=? WHERE guild_id=? AND id=?",
                                 (message_id, guild_id, event_id))
        await self._db().commit()

    async def delete_lan_event(self, guild_id: int, event_id: int) -> bool:
        cursor = await self._db().execute("DELETE FROM lan_events WHERE guild_id=? AND id=?", (guild_id, event_id))
        await self._db().commit()
        return cursor.rowcount > 0

    async def register_lan_attendee(self, guild_id: int, event_id: int, user_id: int) -> bool:
        cursor = await self._db().execute("""INSERT OR IGNORE INTO lan_attendees
            (guild_id, event_id, user_id, registered_at) VALUES (?, ?, ?, ?)""",
            (guild_id, event_id, user_id, datetime.now(timezone.utc).isoformat()))
        await self._db().commit()
        return cursor.rowcount > 0

    async def is_lan_attendee(self, guild_id: int, event_id: int, user_id: int) -> bool:
        cursor = await self._db().execute("SELECT 1 FROM lan_attendees WHERE guild_id=? AND event_id=? AND user_id=?",
                                          (guild_id, event_id, user_id))
        return await cursor.fetchone() is not None

    async def lan_attendees(self, guild_id: int, event_id: int) -> list[int]:
        cursor = await self._db().execute("SELECT user_id FROM lan_attendees WHERE guild_id=? AND event_id=? ORDER BY registered_at",
                                          (guild_id, event_id))
        return [row[0] for row in await cursor.fetchall()]

    async def nominate_all_interests(self, guild_id: int, event_id: int, user_id: int) -> int:
        db = self._db()
        now = datetime.now(timezone.utc).isoformat()
        cursor = await db.execute("""INSERT OR IGNORE INTO lan_nominations
            (guild_id, event_id, user_id, game_id, created_at)
            SELECT i.guild_id, ?, i.user_id, i.game_id, ? FROM interests i
            WHERE i.guild_id=? AND i.user_id=? AND EXISTS (
                SELECT 1 FROM lan_attendees a
                WHERE a.guild_id=? AND a.event_id=? AND a.user_id=?
            )""", (event_id, now, guild_id, user_id, guild_id, event_id, user_id))
        await db.execute("UPDATE lan_attendees SET nominations_initialized=1 WHERE guild_id=? AND event_id=? AND user_id=?",
                         (guild_id, event_id, user_id))
        await db.commit()
        return cursor.rowcount

    async def prepare_lan_nominations(self, guild_id: int, event_id: int, user_id: int) -> None:
        db = self._db()
        cursor = await db.execute("SELECT nominations_initialized FROM lan_attendees WHERE guild_id=? AND event_id=? AND user_id=?",
                                  (guild_id, event_id, user_id))
        attendee = await cursor.fetchone()
        if attendee is None:
            return
        if not attendee[0]:
            now = datetime.now(timezone.utc).isoformat()
            await db.execute("""INSERT OR IGNORE INTO lan_nominations
                (guild_id, event_id, user_id, game_id, created_at)
                SELECT i.guild_id, ?, i.user_id, i.game_id, ? FROM interests i
                WHERE i.guild_id=? AND i.user_id=?""", (event_id, now, guild_id, user_id))
            await db.execute("UPDATE lan_attendees SET nominations_initialized=1 WHERE guild_id=? AND event_id=? AND user_id=?",
                             (guild_id, event_id, user_id))
            await db.commit()

    async def lan_nomination_ids(self, guild_id: int, event_id: int, user_id: int) -> set[int]:
        cursor = await self._db().execute("SELECT game_id FROM lan_nominations WHERE guild_id=? AND event_id=? AND user_id=?",
                                          (guild_id, event_id, user_id))
        return {row[0] for row in await cursor.fetchall()}

    async def update_lan_nominations(self, guild_id: int, event_id: int, user_id: int,
                                     page_game_ids: list[int], selected_game_ids: set[int]) -> None:
        db = self._db()
        if page_game_ids:
            placeholders = ",".join("?" for _ in page_game_ids)
            selection_filter = ""
            selected_params: tuple[int, ...] = ()
            if selected_game_ids:
                selection_filter = f"AND game_id NOT IN ({','.join('?' for _ in selected_game_ids)})"
                selected_params = tuple(selected_game_ids)
            await db.execute(f"""DELETE FROM lan_nominations
                WHERE guild_id=? AND event_id=? AND user_id=? AND game_id IN ({placeholders})
                {selection_filter}""",
                (guild_id, event_id, user_id, *page_game_ids, *selected_params))
        now = datetime.now(timezone.utc).isoformat()
        for game_id in selected_game_ids:
            await db.execute("""INSERT OR IGNORE INTO lan_nominations
                (guild_id, event_id, user_id, game_id, created_at)
                SELECT ?, ?, ?, g.id, ? FROM games g
                WHERE g.guild_id=? AND g.id=? AND EXISTS (
                    SELECT 1 FROM lan_attendees a
                    WHERE a.guild_id=? AND a.event_id=? AND a.user_id=?
                )""", (guild_id, event_id, user_id, now, guild_id, game_id, guild_id, event_id, user_id))
        await db.execute("UPDATE lan_attendees SET nominations_initialized=1 WHERE guild_id=? AND event_id=? AND user_id=?",
                         (guild_id, event_id, user_id))
        await db.commit()

    async def lan_nominations(self, guild_id: int, event_id: int) -> list[tuple[int, Game]]:
        cursor = await self._db().execute("""SELECT n.user_id, g.*,
                (SELECT COUNT(*) FROM interests i WHERE i.guild_id=g.guild_id AND i.game_id=g.id) AS interested_count
            FROM lan_nominations n JOIN games g ON g.id=n.game_id AND g.guild_id=n.guild_id
            WHERE n.guild_id=? AND n.event_id=? ORDER BY g.name COLLATE NOCASE, n.user_id""", (guild_id, event_id))
        result = []
        for row in await cursor.fetchall():
            values = dict(row)
            user_id = values.pop("user_id")
            result.append((user_id, _game(values)))
        return result
