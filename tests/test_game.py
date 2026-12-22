import json
import random
import unittest
from collections import Counter

from goose import views
from goose.game import Game
from goose.model import CARDS, IDLE, Player, Room, RuleError

GROUP = -1001234567890


def user(uid):
    return {"id": uid, "is_bot": False, "first_name": f"Игрок {uid}"}


def chat(cid):
    return {"id": cid, "type": "private" if cid > 0 else "supergroup", "title": "Утки"}


def msg(uid, text, cid=GROUP):
    return {"message": {"chat": chat(cid), "from": user(uid), "message_id": uid, "text": text}}


def callback(uid, data, cid):
    return {
        "callback_query": {
            "id": str(uid),
            "from": user(uid),
            "data": data,
            "message": {"chat": chat(cid), "message_id": 13},
        }
    }


def actions(keys):
    return [b["callback_data"] for row in keys for b in row if "callback_data" in b]


class GameTest(unittest.TestCase):
    def setUp(self):
        self.game = Game("goose_bot")
        self.game.handle(msg(1, "/game@goose_bot"), 100)
        self.r = self.game.find(GROUP)

    def run_update(self, payload):
        self.game.handle(payload, 105)

    def press(self, uid, action, arg=None, *, group=False, fail=False):
        data = views.btn(self.r, "x", action, arg)["callback_data"]
        self.run_update(callback(uid, data, GROUP if group else uid))
        self.assertEqual(self.game.ack.get("show_alert", False), fail, self.game.ack)
        return data

    def join(self, uid, gender="А"):
        self.press(uid, "join", group=True)
        self.assertTrue(self.game.ack["url"].endswith("?start=" + self.r.key))
        self.run_update(msg(uid, "/start " + self.r.key, uid))
        self.assertIn("Без указания пола", json.dumps(self.game.out, ensure_ascii=False))
        self.press(uid, "gender", gender)

    def enroll(self, count=4):
        for i in range(1, count + 1):
            self.join(i)

    def texts(self, cid):
        return "\n".join(o["params"]["text"] for o in self.game.out if o["params"]["chat_id"] == cid)

    def test_round_private_roles_answers_then_vote_and_replay(self):
        self.enroll()
        self.press(1, "begin", group=True)
        goose, question = self.r.goose, self.r.question
        self.assertNotIn(question, self.texts(GROUP))
        self.assertEqual(sum(question in self.texts(i) for i in self.r.players), 3)
        self.assertNotIn(question, self.texts(goose))
        self.assertIn("Вы — гусь", self.texts(goose))
        for uid, value in enumerate([0, 4, 2, 1], 1):
            self.press(uid, "answer", value)
            if uid < 4:
                self.assertEqual(self.texts(GROUP), "")
        self.assertEqual(self.r.phase, "vote")
        self.assertIn("Игрок 1  —  0", self.texts(GROUP))
        self.assertNotIn(question, self.texts(GROUP))
        self.assertNotIn(question, self.texts(goose))
        self.press(1, "vote", 1, fail=True)
        self.press(9, "vote", 1, fail=True)
        for i in self.r.players:
            self.press(i, "vote", goose if i != goose else (i % 4) + 1)
        self.assertIn(question, self.texts(GROUP))
        self.assertIn("Пойман", self.texts(GROUP))
        self.assertEqual(self.r.phase, "lobby")
        self.assertIsNone(self.r.goose)
        for uid, p in self.r.players.items():
            self.assertEqual(p.score, int(uid != goose))
            self.assertIsNone(p.answer)
            self.assertIsNone(p.vote)
        self.press(1, "begin", group=True)
        self.assertNotEqual(question, self.r.question)

    def test_consent_revoke_cancel_and_safe_private_reveal(self):
        self.enroll(3)
        self.press(1, "deck", "black", group=True)
        for uid in range(1, 4):
            self.press(1, "begin", group=True, fail=True)
            self.press(uid, "consent", 1)
        self.press(2, "consent", 0)
        self.press(1, "begin", group=True, fail=True)
        self.press(2, "consent", 1)
        self.join(4)
        self.press(1, "begin", group=True, fail=True)
        self.press(4, "consent", 1)
        self.press(1, "begin", group=True)
        question, goose = self.r.question, self.r.goose
        self.assertNotIn(question, self.texts(goose))
        for uid in self.r.players:
            self.press(uid, "answer", 1)
            self.assertNotIn(question, self.texts(GROUP))
        for uid in self.r.players:
            self.press(uid, "vote", uid % 4 + 1)
            self.assertNotIn(question, self.texts(GROUP))
        self.assertIn(question, self.texts(goose))
        self.assertEqual(self.r.players[goose].score, 2)
        self.press(1, "deck", "grey", group=True)
        self.press(1, "deck", "black", group=True)
        self.assertFalse(any(p.adult for p in self.r.players.values()))

    def test_untrusted_and_outdated_buttons(self):
        self.press(7, "gender", "М", fail=True)
        self.run_update(msg(7, "/start " + self.r.key, 7))
        self.assertIn("Участвовать", self.texts(7))
        self.enroll(3)
        self.press(2, "deck", "black", group=True, fail=True)
        self.press(2, "begin", group=True, fail=True)
        self.press(1, "begin", fail=True)
        self.press(1, "begin", group=True)
        self.press(2, "answer", 4, fail=True)
        self.press(2, "answer", -1, fail=True)
        self.press(2, "answer", 1, group=True, fail=True)
        self.press(2, "answer", 1)
        self.press(2, "answer", 2, fail=True)
        saved = self.press(1, "answer", 3)
        self.run_update(callback(4, saved, 4))
        self.assertTrue(self.game.ack["show_alert"])
        self.press(3, "pass")
        self.assertNotIn("Игрок 3", self.game.out[0]["params"]["text"])
        self.assertEqual(self.r.phase, "lobby")
        self.press(1, "begin", group=True)
        self.run_update(callback(1, saved, 1))
        self.assertTrue(self.game.ack["show_alert"])
        self.assertIsNone(self.r.players[1].answer)

    def test_multiple_groups_and_direct_number(self):
        self.enroll(3)
        self.run_update(msg(1, "/game", -9))
        r2 = self.game.find(-9)
        self.assertNotEqual(self.r.key, r2.key)
        self.run_update(callback(9, views.btn(self.r, "", "join")["callback_data"], -9))
        self.assertTrue(self.game.ack["show_alert"])
        self.press(1, "begin", group=True)
        self.run_update(msg(1, "3", 1))
        self.assertEqual(self.r.players[1].answer, 3)
        self.run_update(msg(2, "15", 2))
        self.assertIsNone(self.r.players[2].answer)
        self.assertEqual(r2.phase, "lobby")

    def test_leave_kick_timeout_and_stop(self):
        self.enroll()
        self.run_update(msg(2, "/kick 1"))
        self.assertEqual(len(self.r.players), 4)
        self.run_update(msg(1, "/kick 2"))
        self.assertNotIn(2, self.r.players)
        self.press(1, "begin", group=True)
        self.run_update(msg(3, "/leave"))
        self.assertEqual(self.r.phase, "lobby")
        self.press(1, "begin", group=True, fail=True)
        self.join(3)
        self.press(1, "begin", group=True)
        self.game.handle(msg(2, "/status"), self.r.expires)
        self.assertEqual(self.r.phase, "lobby")
        self.assertFalse(any(p.score for p in self.r.players.values()))
        self.run_update(msg(2, "/stop"))
        self.assertTrue(self.game.rooms)
        self.run_update(msg(1, "/stop"))
        self.assertFalse(self.game.rooms)

    def test_chat_departure_and_idle_cleanup(self):
        self.enroll()
        self.run_update({"message": {"chat": chat(GROUP), "left_chat_member": user(3)}})
        self.assertNotIn(3, self.r.players)
        self.game.handle(msg(1, "/status"), 106 + IDLE)
        self.assertFalse(self.game.rooms)

    def test_topic_and_other_bot(self):
        update = msg(4, "/game@other", -50)
        self.run_update(update)
        self.assertFalse(self.game.out)
        update["message"].update(text="/game", is_topic_message=True, message_thread_id=17)
        self.run_update(update)
        self.assertEqual(self.game.out[0]["params"]["message_thread_id"], 17)


class DeckTest(unittest.TestCase):
    def test_sizes_and_filters_exhaustion(self):
        self.assertEqual(
            {name: len(cards) for name, cards in CARDS.items()}, {"white": 100, "grey": 50, "black": 50}
        )
        self.assertEqual(
            Counter(t for cards in CARDS.values() for t, _ in cards), {"А": 162, "Ж": 19, "М": 19}
        )
        rng = random.Random(127)
        for color in CARDS:
            for genders in ("МММ", "ЖЖЖ", "МЖМ", "АЖЖ", "ААА"):
                room = Room(-7, "Компания", 1, "Игрок", 100, deck=color)
                room.players = {k: Player("Имя", g, True) for k, g in enumerate(genders, 1)}
                expected = {q for tag, q in CARDS[color] if tag == "А" or tag * 3 == genders}
                found = []
                for _ in range(len(expected) + 1):
                    room.start(1, 100, rng)
                    found.append(room.question)
                    room.reset(105)
                self.assertEqual(set(found[:-1]), expected)
                self.assertNotEqual(found[-2], found[-1])

    def test_large_group_keyboard_boundaries_and_split(self):
        r = Room(-9, "Компания", 1, "Анна", 100)
        r.players = {u: Player("🪿" * 26, "А") for u in range(1, 402)}
        r.start(1, 100)
        for phase, per_page, count in (("answer", 20, 402), ("vote", 10, 400)):
            r.phase = phase
            buttons = []
            for page in range((count + per_page - 1) // per_page):
                _, keys = views.turn(r, 1, page)
                self.assertTrue(all(len(row) <= 8 for row in keys))
                self.assertTrue(all(len(d.encode()) <= 64 for d in actions(keys)))
                buttons.extend(int(d.split(".")[-1]) for d in actions(keys) if "." + phase + "." in d)
            with self.assertRaises(RuleError):
                views.turn(r, 1, 10000)
            self.assertEqual(buttons, list(range(402)) if phase == "answer" else list(range(2, 402)))
        for text in (views.answers(r), views.scores(r)):
            parts = list(views.chunks(text))
            self.assertEqual("\n".join(parts), text)
            self.assertTrue(all(len(s.encode("utf-16-le")) <= 8192 for s in parts))
