"""Synthetic players only. Never contacts Telegram."""

import random
import unittest

from goose.model import Player, Room
from goose.storage import Store
from goose.views import btn
from tests.test_game import GROUP, callback, msg


class LoadTest(unittest.TestCase):
    def test_one_hundred_players_across_sqlite_and_updates(self):
        store = Store(":memory:", "goose_bot")
        self.addCleanup(store.db.close)
        store.process({"update_id": 1, **msg(1, "/game")}, 100)
        room = store.game.find(GROUP)

        def click(uid, action, arg=None, group=False):
            data = btn(room, "Играть", action, arg)["callback_data"]
            update = callback(uid, data, GROUP if group else uid)
            update["update_id"] = store.offset
            ack = store.process(update, 105)
            self.assertFalse(ack.get("show_alert"), ack)
            return update

        ids = list(range(1, 101))
        for uid in ids:
            click(uid, "join", group=True)
            click(uid, "gender", "А")
        click(1, "begin", group=True)
        self.assertEqual(sum(chat > 0 for _, chat, *_ in store.heads()), 100)
        self.assertEqual(room.phase, "answer")
        rng = random.Random(42)
        rng.shuffle(ids)
        for uid in ids:
            update = click(uid, "answer", uid)
            self.assertIsNone(store.process(update, 105))
            click(uid, "confirm", room.players[uid].choice_id)
        self.assertEqual(room.phase, "vote")
        goose = room.goose
        for uid in ids:
            click(uid, "vote", goose if uid != goose else (uid % 100 + 1))
            click(uid, "confirm", room.players[uid].choice_id)
        self.assertEqual(room.phase, "lobby")
        self.assertEqual(sum(p.score for p in room.players.values()), 99)
        self.assertEqual(room.players[goose].score, 0)
        self.assertEqual(
            store.db.execute("SELECT COUNT(*) FROM pending WHERE kind='turn'").fetchone()[0], 0
        )

    def test_thousand_rounds(self):
        rng = random.Random(12)
        room = Room(GROUP, "Стол", 1, "Игрок 1", 0)
        room.players = {k: Player(str(k), "Ж", True) for k in range(1, 9)}
        last = {}
        for turn in range(1000):
            room.decks = [rng.choice(["grey", "white", "black", "red"])]
            room.start(1, turn, rng)
            self.assertNotEqual(last.get(room.deck), room.question)
            last[room.deck] = room.question
            self.assertIn(room.goose, room.players)
            for uid in room.players:
                room.select(uid, "answer", rng.randrange(9))
                room.decide(uid, room.players[uid].choice_id, confirm=True)
            room.advance("vote", turn)
            for uid in room.players:
                room.select(uid, "vote", rng.choice([i for i in room.players if i != uid]))
                room.decide(uid, room.players[uid].choice_id, confirm=True)
            before = sum(p.score for p in room.players.values())
            caught, votes = room.score_round()
            self.assertEqual(sum(votes.values()), 8)
            gain = sum(p.score for p in room.players.values()) - before
            self.assertEqual(gain, votes[room.goose] if caught else 2)
            room.reset(turn)
