import tempfile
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

    async def test_game_is_guild_scoped_and_duplicate_title_is_rejected(self):
        game = await self.db.add_game(100, "Supreme Commander", 7, genre="RTS")
        self.assertIsNotNone(game)
        self.assertEqual((await self.db.get_game(100, game.id)).name, "Supreme Commander")
        self.assertIsNone(await self.db.get_game(200, game.id))
        self.assertIsNone(await self.db.add_game(100, "supreme commander!", 8))
        self.assertIsNotNone(await self.db.add_game(200, "Supreme Commander", 8))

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
