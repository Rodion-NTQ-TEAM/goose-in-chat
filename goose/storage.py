"""Commit state, next Telegram update ID and pending deliveries together."""

import json
import sqlite3

from .game import Game
from .model import Room


class Store:
    def __init__(self, path, username):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS rooms(key TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS pending(
                id INTEGER PRIMARY KEY, chat INTEGER, scope TEXT, rev INTEGER,
                kind TEXT, payload TEXT NOT NULL, attempts INTEGER DEFAULT 0,
                ready REAL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS by_chat ON pending(chat,id);
            CREATE INDEX IF NOT EXISTS by_room ON pending(scope,kind);
            CREATE TABLE IF NOT EXISTS cursor(bot TEXT PRIMARY KEY, next_id INTEGER);
        """)
        row = self.db.execute("SELECT bot, next_id FROM cursor").fetchone()
        if row and row[0] != username:
            raise RuntimeError("Укажите отдельный файл базы для этого бота.")
        self.offset = row[1] if row else 0
        self.game = Game(
            username,
            [Room.restore(json.loads(body)) for (body,) in self.db.execute("SELECT body FROM rooms")],
        )

    def save(self, update_id=None):
        game = self.game
        with self.db:
            for key in game.dirty:
                if key in game.rooms:
                    room = game.rooms[key]
                    self.db.execute(
                        "INSERT OR REPLACE INTO rooms VALUES(?,?)",
                        (key, json.dumps(room.snapshot(), ensure_ascii=False)),
                    )
                    self.db.execute("DELETE FROM pending WHERE scope=? AND rev<>?", (key, room.rev))
                else:
                    self.db.execute("DELETE FROM rooms WHERE key=?", (key,))
                    self.db.execute("DELETE FROM pending WHERE scope=?", (key,))
            for req in game.out:
                key = req["key"]
                if key and (key not in game.rooms or game.rooms[key].rev != req["rev"]):
                    continue
                if req["kind"] == "panel":
                    self.db.execute("DELETE FROM pending WHERE scope=? AND kind='panel'", (key,))
                self.db.execute(
                    """INSERT INTO pending(chat,scope,rev,kind,payload)
                                    VALUES(?,?,?,?,?)""",
                    (
                        req["params"]["chat_id"],
                        key,
                        req["rev"],
                        req["kind"],
                        json.dumps(req, ensure_ascii=False),
                    ),
                )
            if update_id is not None:
                self.db.execute("INSERT OR REPLACE INTO cursor VALUES(?,?)", (game.username, update_id + 1))
        if update_id is not None:
            self.offset = update_id + 1
        game.out.clear()
        game.dirty.clear()

    def process(self, update, now=None):
        if update["update_id"] < self.offset:
            return None
        self.game.handle(update, now)
        self.save(update["update_id"])
        return self.game.ack

    def tick(self, now=None):
        self.game.begin(now)
        self.game.expire()
        if self.game.dirty:
            self.save()

    def heads(self):
        # A slow chat cannot block the queue for other chats.
        return list(
            self.db.execute("""SELECT id, chat, payload, attempts, ready FROM pending
                                       WHERE id IN (SELECT MIN(id) FROM pending GROUP BY chat)
                                       ORDER BY id""")
        )

    def retry(self, mid, when):
        with self.db:
            self.db.execute("UPDATE pending SET ready=?, attempts=attempts+1 WHERE id=?", (when, mid))

    def delivered(self, mid, req, result):
        room = self.game.rooms.get(req["key"])
        with self.db:
            self.db.execute("DELETE FROM pending WHERE id=?", (mid,))
            if room and req["kind"] == "panel" and result and isinstance(result, dict):
                room.panel = result["message_id"]
                self.db.execute(
                    "UPDATE rooms SET body=? WHERE key=?",
                    (json.dumps(room.snapshot(), ensure_ascii=False), room.key),
                )

    def failed(self, mid, req, now):
        game = self.game
        game.begin(now)
        room = game.rooms.get(req["key"])
        uid = req["params"]["chat_id"]
        with self.db:
            self.db.execute("DELETE FROM pending WHERE id=?", (mid,))
            if not room or req["rev"] != room.rev:
                return
            if req["kind"] == "turn" and uid in room.players:
                game.cancel(
                    room,
                    f"Не удалось отправить личное сообщение игроку {room.players[uid].name}. "
                    "Откройте бота через /start или исключите игрока командой /kick. Раунд отменён.",
                )
            elif req["kind"] == "panel" and "message_id" in req["params"]:
                room.panel = None
                game.dirty.add(room.key)
                game.panel(room)
            self.save()
