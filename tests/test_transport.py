import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from goose import views
from goose.model import Player
from goose.storage import Store
from goose.telegram import APIError, Runner, Telegram, run
from tests.test_game import GROUP, callback, msg


class Wire:
    def __init__(self):
        self.sent = []
        self.failure = None

    def __call__(self, method, **params):
        if self.failure:
            failure, self.failure = self.failure, None
            raise failure
        self.sent.append((method, params))
        return {"message_id": len(self.sent)}


class TransportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "game.sqlite3"
        self.store = Store(self.path, "goose_bot")
        self.addCleanup(lambda: self.store.db.close())
        self.wire = Wire()
        self.runner = Runner(self.store, self.wire)
        self.store.process(dict(msg(1, "/game"), update_id=12), 100)
        self.runner.flush(100)
        self.room = self.store.game.find(GROUP)
        self.assertEqual(self.room.panel, 1)
        self.room.players = {k: Player(f"Имя {k}", "А") for k in range(1, 5)}

    def button(self, uid, action, arg=None, remote=False):
        data = views.btn(self.room, "Ход", action, arg)["callback_data"]
        return dict(callback(uid, data, GROUP if remote else uid), update_id=self.store.offset)

    def test_persistent_round_queue_offset_and_duplicate_update(self):
        start = self.button(1, "begin", remote=True)
        self.store.process(start, 102)
        secret = self.room.question
        goose = self.room.goose
        self.assertEqual(len(self.store.heads()), 5)
        self.store.db.close()
        self.store = Store(self.path, "goose_bot")
        self.assertIsNone(self.store.process(start, 104))
        self.assertEqual(self.store.offset, start["update_id"] + 1)
        restored = self.store.game.find(GROUP)
        self.assertEqual(restored.goose, goose)
        self.assertEqual(restored.question, secret)
        Runner(self.store, self.wire).flush(106)
        self.assertFalse(self.store.heads())
        self.assertEqual(len(self.wire.sent), 6)
        for method, params in self.wire.sent[1:]:
            self.assertEqual(method, "sendMessage")
            self.assertEqual(secret in params["text"], params["chat_id"] not in (GROUP, goose))
        self.room = restored
        self.store.process(self.button(goose, "answer", 0), 107)
        self.store.db.close()
        self.store = Store(self.path, "goose_bot")
        self.room = self.store.game.find(GROUP)
        player = self.room.players[goose]
        self.assertIsNone(player.answer)
        self.assertEqual(player.pending, 0)
        self.store.process(self.button(goose, "confirm", player.choice_id), 108)
        self.assertEqual(player.answer, 0)
        self.store.process(dict(msg(1, "/stop"), update_id=17), 109)
        self.assertFalse(self.store.game.rooms)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0], 0)

    def test_rate_limit_and_retry(self):
        self.store.process(dict(msg(2, "/status"), update_id=14), 105)
        self.wire.failure = APIError(429, 7)
        self.runner.flush(105)
        self.runner.flush(111)
        self.assertEqual(len(self.wire.sent), 1)
        self.runner.flush(113)
        self.assertEqual(len(self.wire.sent), 2)
        self.assertFalse(self.store.heads())

    def test_undeliverable_role_ends_round(self):
        self.store.process(self.button(1, "begin", remote=True), 101)
        # Group is still on cooldown. The failed request is the first private role.
        self.wire.failure = APIError(403)
        with redirect_stderr(io.StringIO()):
            self.runner.flush(102)
        self.assertEqual(self.room.phase, "lobby")
        self.assertIsNone(self.room.goose)
        self.assertTrue(all(chat == GROUP for _, chat, *_ in self.store.heads()))
        for t in (110, 115, 120):
            self.runner.flush(t)
        self.assertTrue(any("Не удалось отправить" in req["text"] for _, req in self.wire.sent))

    def test_merge_panels_and_replace_deleted_message(self):
        for uid in (1, 2, 3):
            self.store.process(self.button(uid, "gender", "М"), 103)
        count = self.store.db.execute("SELECT COUNT(*) FROM pending WHERE kind='panel'").fetchone()[0]
        self.assertEqual(count, 1)
        self.runner.flush(103)
        self.wire.failure = APIError(400)
        with redirect_stderr(io.StringIO()):
            self.runner.flush(107)
        self.runner.flush(110)
        self.assertEqual(self.wire.sent[-1][0], "sendMessage")
        self.assertGreater(self.room.panel, 1)

    def test_late_private_actions_and_terminal_cleanup(self):
        self.store.process(self.button(1, "begin", remote=True), 105)
        self.store.tick(1000)
        self.assertEqual(self.room.phase, "lobby")
        self.assertFalse(any(c > 0 for _, c, *_ in self.store.heads()))
        self.store.tick(100000)
        self.assertFalse(self.store.game.rooms)

    def test_http_protocol(self):
        client = Telegram("unused")
        with patch(
            "goose.telegram.urlopen", return_value=io.BytesIO(b'{"ok":true,"result":123}')
        ) as request:
            self.assertEqual(client("sendMessage", text="🪿", chat_id=1), 123)
            raw = request.call_args.args[0]
            self.assertEqual(json.loads(raw.data)["text"], "🪿")
            self.assertEqual(raw.get_method(), "POST")
        body = io.BytesIO(b'{"ok":false,"error_code":429,"parameters":{"retry_after":2}}')
        with patch("goose.telegram.urlopen", side_effect=HTTPError("hidden", 429, "", {}, body)):
            with self.assertRaises(APIError) as caught:
                client("getMe")
            self.assertEqual((caught.exception.code, caught.exception.retry), (429, 2))
        with patch("goose.telegram.urlopen", side_effect=URLError("hidden")):
            with self.assertRaises(APIError) as caught:
                client("getMe")
            self.assertNotIn("hidden", str(caught.exception))

    def test_refuse_to_replace_webhook(self):
        with patch("goose.telegram.Telegram") as client:
            client.return_value.side_effect = [{"username": "goose_bot"}, {"url": "active"}]
            with self.assertRaisesRegex(RuntimeError, "webhook"):
                run("unused", self.path)
            self.assertEqual(client.return_value.call_count, 2)
