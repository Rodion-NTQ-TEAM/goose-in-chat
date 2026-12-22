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

    def submit(self, uid, action, value):
        self.press(uid, action, value)
        p = self.r.players[uid]
        self.assertEqual(p.pending, value)
        self.assertIsNone(getattr(p, action))
        keyboard = self.game.out[0]["params"]["reply_markup"]["inline_keyboard"]
        self.assertIn("Подтвердить", keyboard[0][0]["text"])
        self.assertIn("Изменить", keyboard[1][0]["text"])
        self.assertEqual(self.texts(GROUP), "")
        self.run_update(callback(uid, keyboard[0][0]["callback_data"], uid))
        self.assertFalse(self.game.ack.get("show_alert"), self.game.ack)

    def test_two_buttons_from_the_same_lobby(self):
        _, rows = views.group_view(self.r, self.game.username)
        for data in actions(rows):
            if data.endswith((".deck.grey", ".deck.red")):
                self.run_update(callback(1, data, GROUP))
                self.assertFalse(self.game.ack.get("show_alert"))
        self.assertEqual(self.r.decks, ["white", "grey", "red"])

    def test_toggle_all_consent_and_history(self):
        self.enroll()
        self.press(1, "deck", "white", group=True, fail=True)
        self.press(2, "deck", "all", group=True, fail=True)
        self.press(1, "deck", "all", group=True)
        self.assertIn("212", self.texts(GROUP))
        self.press(1, "begin", group=True, fail=True)
        for uid in self.r.players:
            self.press(uid, "consent", 1)
        self.press(1, "deck", "red", group=True)
        self.assertTrue(all(p.adult for p in self.r.players.values()))
        self.press(1, "deck", "black", group=True)
        self.assertFalse(any(p.adult for p in self.r.players.values()))
        self.press(1, "deck", "red", group=True)
        self.assertEqual(len(self.r.pool()), 174)
        self.press(1, "begin", group=True)
        self.assertNotEqual(self.r.deck, "black")
        restored = Room.restore(self.r.snapshot())
        self.assertEqual(restored.decks, ["white", "grey", "red"])
        self.assertEqual(restored.question, self.r.question)

    def test_old_room_keeps_its_single_deck(self):
        saved = self.r.snapshot()
        del saved["decks"]
        saved["deck"] = "grey"
        self.assertEqual(Room.restore(saved).decks, ["grey"])

    def test_red_deck_from_lobby_to_discussion(self):
        self.enroll()
        _, rows = views.group_view(self.r, self.game.username)
        red = next(b for row in rows for b in row if "Провокации" in b["text"])
        self.run_update(callback(1, red["callback_data"], GROUP))
        self.assertEqual(self.r.decks, ["white", "red"])
        self.press(1, "deck", "white", group=True)
        self.assertIn("пропустить", self.texts(GROUP))
        self.press(1, "begin", group=True)
        self.assertIn(("А", self.r.question), CARDS["red"])
        self.assertNotIn(self.r.question, self.texts(self.r.goose))
        for uid in self.r.players:
            self.submit(uid, "answer", 0)
        self.assertIn(self.r.question, self.texts(GROUP))
        self.assertIn(self.r.question, self.texts(self.r.goose))
        self.press(self.r.goose, "pass")
        self.assertEqual(self.r.phase, "lobby")
        self.assertFalse(any(p.score for p in self.r.players.values()))

    def test_round_private_roles_answers_then_vote_and_replay(self):
        self.enroll()
        self.press(1, "begin", group=True)
        goose, question = self.r.goose, self.r.question
        self.assertNotIn(question, self.texts(GROUP))
        self.assertEqual(sum(question in self.texts(i) for i in self.r.players), 3)
        self.assertNotIn(question, self.texts(goose))
        self.assertIn("Вы — гусь", self.texts(goose))
        for uid, value in enumerate([0, 4, 2, 1], 1):
            self.submit(uid, "answer", value)
            if uid < 4:
                self.assertEqual(self.texts(GROUP), "")
        self.assertEqual(self.r.phase, "vote")
        self.assertIn("Игрок 1  —  0", self.texts(GROUP))
        self.assertIn(question, self.texts(GROUP))
        self.assertIn(question, self.texts(goose))
        self.assertNotIn("Гусь —", self.texts(GROUP))
        self.run_update(msg(1, "/status"))
        self.assertIn(question, self.texts(GROUP))
        self.press(1, "vote", 1, fail=True)
        self.press(9, "vote", 1, fail=True)
        for i in self.r.players:
            self.submit(i, "vote", goose if i != goose else (i % 4) + 1)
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
        self.press(1, "deck", "white", group=True)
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
            self.submit(uid, "answer", 1)
            self.assertNotIn(question, self.texts(GROUP))
        for uid in self.r.players:
            self.assertIn(question, self.texts(uid))
        self.run_update(msg(goose, "/status"))
        self.assertNotIn(question, self.texts(GROUP))
        for uid in self.r.players:
            self.submit(uid, "vote", uid % 4 + 1)
            self.assertNotIn(question, self.texts(GROUP))
        self.assertEqual(self.r.players[goose].score, 2)
        self.press(1, "deck", "grey", group=True)
        self.press(1, "deck", "black", group=True)
        self.press(1, "deck", "white", group=True)
        self.assertFalse(any(p.adult for p in self.r.players.values()))

    def test_group_disclosure_requires_unanimous_consent(self):
        self.enroll(3)
        self.press(1, "deck", "black", group=True)
        self.press(1, "deck", "white", group=True)
        for uid in self.r.players:
            self.press(uid, "consent", "group")
        self.press(2, "consent", 1)
        self.assertFalse(self.r.public_card)
        self.press(2, "consent", "group")
        self.press(1, "begin", group=True)
        question = self.r.question
        for uid in self.r.players:
            self.submit(uid, "answer", 2)
        self.assertIn(question, self.texts(GROUP))
        self.assertIn(question, self.texts(self.r.goose))
        self.press(2, "pass")
        self.press(1, "deck", "grey", group=True)
        self.press(1, "deck", "black", group=True)
        self.assertFalse(any(p.share_adult_card for p in self.r.players.values()))

    def test_existing_adult_consent_keeps_the_question_private(self):
        self.enroll(3)
        self.press(1, "deck", "black", group=True)
        self.press(1, "deck", "white", group=True)
        saved = self.r.snapshot()
        for player in saved["players"].values():
            player["adult"] = True
            for key in ("share_adult_card", "choice_id", "pending"):
                del player[key]
        self.r = Room.restore(saved)
        self.game.rooms[self.r.key] = self.r
        self.press(1, "begin", group=True)
        for uid in self.r.players:
            self.submit(uid, "answer", 1)
        self.assertIn(self.r.question, self.texts(self.r.goose))
        self.assertNotIn(self.r.question, self.texts(GROUP))

    def test_unconfirmed_choice_expires_without_revealing_the_question(self):
        self.enroll(3)
        self.press(1, "begin", group=True)
        self.submit(1, "answer", 3)
        self.submit(2, "answer", 3)
        self.press(3, "answer", 0)
        secret = self.r.question
        old = views.btn(self.r, "", "confirm", self.r.players[3].choice_id)
        self.game.handle(callback(3, old["callback_data"], 3), self.r.expires)
        self.assertTrue(self.game.ack["show_alert"])
        self.assertEqual(self.r.phase, "lobby")
        self.assertNotIn(secret, self.texts(GROUP))
        self.assertTrue(all(p.pending is None and p.answer is None for p in self.r.players.values()))

    def test_goose_can_revise_last_answer_and_vote_without_early_reveal(self):
        self.enroll()
        self.press(1, "deck", "grey", group=True)
        self.press(1, "begin", group=True)
        goose = self.r.goose
        others = [uid for uid in self.r.players if uid != goose]
        for uid in others:
            self.submit(uid, "answer", 2)
        self.press(goose, "answer", 4)
        p = self.r.players[goose]
        old = p.choice_id
        self.assertEqual(self.r.phase, "answer")
        self.assertNotIn(self.r.question, self.texts(goose))
        self.run_update(msg(goose, "/status", goose))
        self.assertIn("Ваш ответ — 4", self.texts(goose))
        self.assertNotIn(self.r.question, self.texts(goose))
        self.run_update(msg(goose, "/status"))
        self.assertIn("3 из 4", self.texts(GROUP))
        self.assertNotIn(self.r.question, self.texts(GROUP))
        self.press(goose, "change", old)
        self.press(goose, "answer", 0)
        self.press(goose, "confirm", old, fail=True)
        self.assertIsNone(p.answer)
        saved = self.press(goose, "confirm", p.choice_id)
        self.assertIn(self.r.question, self.texts(goose))
        self.assertIn(self.r.question, self.texts(GROUP))
        self.assertIn(f"Игрок {goose}  —  0", self.texts(GROUP))
        self.run_update(callback(goose, saved, goose))
        self.assertTrue(self.game.ack["show_alert"])
        for uid in others:
            self.submit(uid, "vote", goose)
        self.press(goose, "vote", others[0])
        self.assertIn(f"Игрок {others[0]}", self.texts(goose))
        self.assertEqual(self.r.phase, "vote")
        self.assertFalse(any(p.score for p in self.r.players.values()))
        self.press(goose, "change", p.choice_id)
        self.submit(goose, "vote", others[1])
        self.assertIn(f"Игрок {others[1]}  —  1 🗳", self.texts(GROUP))
        self.assertIn("Пойман", self.texts(GROUP))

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
        self.press(2, "confirm", self.r.players[2].choice_id)
        self.press(2, "confirm", self.r.players[2].choice_id, fail=True)
        self.press(2, "answer", 2, fail=True)
        saved = self.press(1, "answer", 3)
        self.run_update(callback(4, saved, 4))
        self.assertTrue(self.game.ack["show_alert"])
        self.press(3, "pass")
        self.assertIsNone(self.r.players[1].pending)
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
        self.assertIsNone(self.r.players[1].answer)
        self.assertIn("Ваш ответ — 3", self.texts(1))
        self.press(1, "confirm", self.r.players[1].choice_id)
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
    def test_all_combinations_no_repeats_until_pool_exhausted(self):
        from itertools import combinations

        rng = random.Random(18)
        for size in range(1, 5):
            for selection in combinations(CARDS, size):
                r = Room(-1, "Test", 1, "Host", 100, decks=list(selection))
                r.players = {uid: Player(str(uid), "А", True) for uid in range(1, 4)}
                expected = {(c, q) for c in selection for t, q in CARDS[c] if t == "А"}
                drawn = []
                for _ in range(len(expected) + 1):
                    r.start(1, 100, rng)
                    drawn.append((r.deck, r.question))
                    self.assertEqual(r.public_card, r.deck != "black")
                    r.reset(101)
                self.assertEqual(set(drawn[:-1]), expected)
                self.assertNotEqual(drawn[-2], drawn[-1])

    def test_sizes_and_filters_exhaustion(self):
        self.assertEqual(
            {name: len(cards) for name, cards in CARDS.items()},
            {"white": 100, "grey": 50, "black": 50, "red": 50},
        )
        self.assertEqual(
            Counter(t for cards in CARDS.values() for t, _ in cards), {"А": 212, "Ж": 19, "М": 19}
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
