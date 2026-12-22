import json
import threading
import unittest
from urllib.request import Request, urlopen

from goose.demo import Table, table_server
from goose.model import RuleError


class DemoTest(unittest.TestCase):
    def test_mixed_selection_and_consent(self):
        table = Table()
        data = dict(step=0, action="begin", people=table.state()["people"])
        for decks in ([], ["white", "white"], ["bad"]):
            with self.assertRaises(RuleError):
                table.act(dict(data, decks=decks))
        table.act(dict(data, decks=["red", "black"]))
        self.assertEqual(table.panel, "consent")
        self.assertEqual(table.state()["decks"], ["red", "black"])
        self.assertIsNone(table.room.goose)

    def test_local_handoff_and_reveal(self):
        table = Table()

        def move(action, **fields):
            table.act({"step": table.step, "action": action, **fields})
            return table.state()

        for color in ("black", "grey", "white", "red"):
            people = table.state()["people"]
            move("begin", people=people, deck=color)
            if color == "black":
                for _ in people:
                    self.assertEqual(table.panel, "consent")
                    self.assertIsNone(table.room.goose)
                    move("consent")
            questions = []
            for _ in people:
                self.assertNotIn("card", table.state())
                self.assertNotIn("goose", table.state())
                questions.append(move("show")["card"])
                with self.assertRaises(RuleError):
                    move("answer", value=5)
                state = move("answer", value=4)
                self.assertEqual(state["pending"], 4)
                self.assertNotIn("answers", state)
                self.assertNotIn("question", state)
                self.assertNotIn("pending", move("change"))
                self.assertEqual(move("answer", value=0)["pending"], 0)
                self.assertNotIn("pending", move("confirm"))
            self.assertEqual(questions.count(None), 1)
            self.assertEqual(len(set(questions)), 2)
            self.assertEqual(table.panel, "discuss")
            self.assertIn(table.state()["question"], questions)
            self.assertEqual(table.state()["answers"], [0] * 4)
            self.assertNotIn("goose", table.state())
            move("discuss")
            for uid in range(1, 5):
                move("show")
                with self.assertRaises(RuleError):
                    move("vote", value=uid)
                move("vote", value=((uid + 1) % 4) + 1)
                move("change")
                state = move("vote", value=(uid % 4) + 1)
                self.assertNotIn("goose", state)
                self.assertEqual(state["panel"], "vote")
                result = move("confirm")
                self.assertNotIn("pending", result)
            self.assertFalse(result["caught"])
            self.assertEqual(result["goose"], questions.index(None) + 1)
            self.assertIn(result["question"], questions)
            move("reset")
        self.assertEqual(sum(p.score for p in table.room.players.values()), 8)

    def test_server_returns_no_card_before_reveal(self):
        with table_server() as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(base + "/", timeout=3) as response:
                    self.assertIn("Кто гусь?", response.read().decode())
                with urlopen(base + "/state", timeout=3) as response:
                    state = json.load(response)
                payload = {"action": "begin", "step": 0, "people": state["people"], "deck": "white"}
                req = Request(
                    base + "/action",
                    json.dumps(payload).encode(),
                    {"Content-Type": "application/json", "Origin": base},
                )
                with urlopen(req, timeout=3) as response:
                    state = json.load(response)
                self.assertEqual(state["panel"], "answer")
                self.assertNotIn("card", state)
            finally:
                server.shutdown()
                thread.join(3)

    def test_duplicate_click(self):
        table = Table()
        start = {"step": 0, "action": "begin", "people": table.state()["people"], "deck": "white"}
        table.act(start)
        with self.assertRaises(RuleError):
            table.act(start)
        self.assertEqual(table.room.number, 1)
