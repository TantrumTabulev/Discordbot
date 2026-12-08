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
            description="Real-time strategy", url="https://example.com/game",
        )
        self.assertIsNotNone(game)
        self.assertEqual(game.normalized_name, "supreme commander")
        self.assertEqual(game.url, "https://example.com/game")
        self.assertEqual(game.description, "Real-time strategy")
        self.assertIsNone(game.max_players)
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

    async def test_lan_event_attendance_and_game_nominations(self):
        factorio = await self.db.add_game(100, "Factorio", 7)
        deep_rock = await self.db.add_game(100, "Deep Rock Galactic", 7)
        unrelated = await self.db.add_game(100, "Portal 2", 7)
        await self.db.set_interest(100, factorio.id, 42, True)
        await self.db.set_interest(100, deep_rock.id, 42, True)

        event = await self.db.create_lan_event(100, 7, "Saturday at 10:00", "Community hall")
        self.assertEqual(event.id, (await self.db.get_lan_event(100, event.id)).id)
        self.assertTrue(await self.db.register_lan_attendee(100, event.id, 42))
        self.assertFalse(await self.db.register_lan_attendee(100, event.id, 42))
        self.assertTrue(await self.db.is_lan_attendee(100, event.id, 42))
        self.assertEqual([42], await self.db.lan_attendees(100, event.id))

        self.assertEqual(2, await self.db.nominate_all_interests(100, event.id, 42))
        self.assertEqual({factorio.id, deep_rock.id}, await self.db.lan_nomination_ids(100, event.id, 42))
        await self.db.update_lan_nominations(
            100, event.id, 42, [factorio.id, deep_rock.id, unrelated.id], {deep_rock.id, unrelated.id},
        )
        self.assertEqual({deep_rock.id, unrelated.id}, await self.db.lan_nomination_ids(100, event.id, 42))
        self.assertEqual(1, (await self.db.get_lan_event(100, event.id)).attendee_count)
        nominations = await self.db.lan_nominations(100, event.id)
        self.assertEqual({deep_rock.id, unrelated.id}, {game.id for _, game in nominations})

    async def test_curating_lan_nominations_starts_with_registered_interests(self):
        game = await self.db.add_game(100, "Stardew Valley", 7)
        await self.db.set_interest(100, game.id, 42, True)
        event = await self.db.create_lan_event(100, 7, "Tomorrow", "At home")
        await self.db.register_lan_attendee(100, event.id, 42)

        await self.db.prepare_lan_nominations(100, event.id, 42)
        self.assertEqual({game.id}, await self.db.lan_nomination_ids(100, event.id, 42))
        await self.db.update_lan_nominations(100, event.id, 42, [game.id], set())
        await self.db.prepare_lan_nominations(100, event.id, 42)
        self.assertEqual(set(), await self.db.lan_nomination_ids(100, event.id, 42))

    async def test_bulk_interest_selection_adds_and_removes_only_current_page(self):
        factorio = await self.db.add_game(100, "Factorio", 7)
        portal = await self.db.add_game(100, "Portal 2", 7)
        stardew = await self.db.add_game(100, "Stardew Valley", 7)
        await self.db.set_interest(100, stardew.id, 42, True)

        added = await self.db.set_page_interests(100, 42, [factorio.id, portal.id], {factorio.id})
        self.assertEqual([factorio.id], added)
        self.assertEqual({factorio.id, stardew.id}, await self.db.interest_ids(100, 42, [factorio.id, portal.id, stardew.id]))
        added_again = await self.db.set_page_interests(100, 42, [factorio.id, portal.id], {portal.id})
        self.assertEqual([portal.id], added_again)
        self.assertEqual({portal.id, stardew.id}, await self.db.interest_ids(100, 42, [factorio.id, portal.id, stardew.id]))


if __name__ == "__main__":
    unittest.main()
