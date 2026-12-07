import tempfile
import sqlite3
import unittest
from pathlib import Path

from database import Database


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "test.sqlite3")
        await self.db.open()

    async def asyncTearDown(self):
        await self.db.close()
        self.temp.cleanup()

    async def test_game_creation_maps_database_row_to_model_and_persists_url(self):
        game = await self.db.add_game(
            100, "Supreme Commander", 7,
            description="Real-time strategy", url="https://example.com/game", max_players=8,
        )
        self.assertIsNotNone(game)
        self.assertEqual(game.normalized_name, "supreme commander")
        self.assertEqual(game.url, "https://example.com/game")
        self.assertEqual(game.description, "Real-time strategy")
        self.assertEqual(game.max_players, 8)
        self.assertEqual((await self.db.get_game(100, game.id)).url, "https://example.com/game")
        self.assertIsNone(await self.db.get_game(200, game.id))
        self.assertIsNone(await self.db.add_game(100, "supreme commander!", 8))
        self.assertIsNotNone(await self.db.add_game(200, "Supreme Commander", 8))

    async def test_all_game_queries_return_model_compatible_rows(self):
        game = await self.db.add_game(100, "Deep Rock Galactic", 7, url="https://example.com")
        await self.db.set_interest(100, game.id, 42, True)

        self.assertEqual(game.id, (await self.db.find_exact(100, "deep rock galactic")).id)
        self.assertEqual(game.id, (await self.db.similar_games(100, "Deep Rock"))[0].id)
        self.assertEqual(game.id, (await self.db.list_games(100))[0].id)
        self.assertEqual(game.id, (await self.db.user_games(100, 42))[0].id)

    async def test_open_migrates_existing_database_to_add_game_url(self):
        await self.db.close()
        connection = sqlite3.connect(self.db.path)
        connection.executescript("""
            CREATE TABLE games (
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
                name TEXT NOT NULL, normalized_name TEXT NOT NULL, description TEXT,
                genre TEXT, platform TEXT, max_players INTEGER, created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL, UNIQUE (guild_id, normalized_name)
            );
            CREATE TABLE interests (
                guild_id INTEGER NOT NULL, game_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL, PRIMARY KEY (guild_id, game_id, user_id),
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
            );
            INSERT INTO games (guild_id, name, normalized_name, created_by, created_at)
            VALUES (100, 'Existing Game', 'existing game', 7, '2026-01-01T00:00:00+00:00');
        """)
        connection.commit()
        connection.close()

        await self.db.open()
        game = await self.db.get_game(100, 1)
        self.assertEqual(game.name, "Existing Game")
        self.assertIsNone(game.url)
        created = await self.db.add_game(100, "New Game", 8, url="https://example.com")
        self.assertEqual(created.url, "https://example.com")

    async def test_interest_is_unique_and_removal_cascades(self):
        game = await self.db.add_game(100, "Factorio", 7)
        self.assertTrue(await self.db.set_interest(100, game.id, 42, True))
        self.assertFalse(await self.db.set_interest(100, game.id, 42, True))
        self.assertTrue(await self.db.has_interest(100, game.id, 42))
        self.assertEqual([42], await self.db.interested_users(100, game.id))
        await self.db.remove_game(100, game.id)
        self.assertEqual([], await self.db.interested_users(100, game.id))

    async def test_personal_interest_list_and_search(self):
        game = await self.db.add_game(100, "Deep Rock Galactic", 7)
        await self.db.set_interest(100, game.id, 42, True)
        self.assertEqual([game.id], [g.id for g in await self.db.user_games(100, 42)])
        self.assertEqual([game.id], [g.id for g in await self.db.list_games(100, query="rock")])
        self.assertEqual(0, await self.db.game_count(100, query="missing"))


if __name__ == "__main__":
    unittest.main()
