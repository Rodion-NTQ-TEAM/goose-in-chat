"""Small Bot API client. Never put request URLs, tokens or update bodies in logs."""

from __future__ import annotations

import json
import sys
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .storage import Store

COMMANDS = [
    ("game", "Открыть игру в группе"),
    ("status", "Состав или текущий ход"),
    ("help", "Правила игры"),
    ("score", "Таблица очков"),
    ("next", "Начать раунд"),
    ("skip", "Пропустить раунд"),
    ("leave", "Выйти из игры"),
    ("kick", "Убрать игрока по номеру"),
    ("stop", "Завершить игру"),
]


class APIError(Exception):
    def __init__(self, code, retry=0, unchanged=False):
        self.code, self.retry, self.unchanged = code, retry, unchanged
        super().__init__(f"Telegram API ({code})")


class Telegram:
    def __init__(self, token):
        self._base = "https://api.telegram.org/bot" + token + "/"

    def __call__(self, method, **params):
        request = Request(
            self._base + method,
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            try:
                response = urlopen(request, timeout=15 + params.get("timeout", 0))
            except HTTPError as exc:
                response = exc
            with response:
                payload = json.load(response)
            if not payload.get("ok"):
                raise APIError(
                    payload.get("error_code", 500),
                    payload.get("parameters", {}).get("retry_after", 0),
                    "message is not modified" in payload.get("description", "").lower(),
                )
            return payload["result"]
        except (URLError, OSError, HTTPException, ValueError, KeyError):
            raise APIError(503) from None


class Runner:
    def __init__(self, store, api):
        self.store = store
        self.api = api
        self.ready = {}
        self.pause = 0

    def flush(self, now):
        if now < self.pause:
            return True
        self.ready = {k: t for k, t in self.ready.items() if t > now}
        rows = self.store.heads()
        sent = 0
        for mid, chat, payload, attempts, ready in rows:
            if max(self.ready.get(chat, 0), ready) > now:
                continue
            req = json.loads(payload)
            try:
                result = self.api(req["method"], **req["params"])
            except APIError as err:
                if err.code in {401, 409}:
                    raise
                if err.unchanged:
                    self.store.delivered(mid, req, None)
                elif err.code == 429:
                    self.pause = now + max(err.retry, 1)
                    self.store.retry(mid, self.pause)
                    break
                elif err.code >= 500 and attempts < 5:
                    self.store.retry(mid, now + 2**attempts)
                else:
                    print(f"Сообщение не доставлено. Код Telegram {err.code}.", file=sys.stderr)
                    self.store.failed(mid, req, int(now))
                    break  # Other queued roles may have been cancelled.
            else:
                self.store.delivered(mid, req, result)
            self.ready[chat] = now + (3.1 if chat < 0 else 1.05)
            sent += 1
            if sent >= 20:
                break
        if sent:
            self.pause = now + sent / 24
        return bool(rows)

    def poll(self):
        delay = 1
        while True:
            self.store.tick()
            busy = self.flush(time.time())
            timeout = 1 if busy else 20
            if self.store.game.rooms:
                due = min(r.expires for r in self.store.game.rooms.values())
                timeout = max(0, min(timeout, due - int(time.time())))
            try:
                updates = self.api(
                    "getUpdates",
                    offset=self.store.offset,
                    timeout=timeout,
                    allowed_updates=["message", "callback_query", "my_chat_member"],
                )
                delay = 1
            except APIError as err:
                if err.code in {401, 409}:
                    raise
                print(f"Нет связи с Telegram ({err.code}). Повторяем подключение.", file=sys.stderr)
                time.sleep(max(delay, err.retry))
                delay = min(delay * 2, 30)
                continue
            for update in updates:
                ack = self.store.process(update)
                if ack:
                    try:
                        self.api("answerCallbackQuery", **ack)
                    except APIError:
                        # Old callback IDs can expire. The game state was already committed.
                        pass


def run(token, path):
    api = Telegram(token)
    me = api("getMe")
    if api("getWebhookInfo").get("url"):
        raise RuntimeError("У бота активен webhook. Используйте отдельного бота для игры.")
    if not me.get("can_join_groups", True):
        raise RuntimeError("Разрешите добавление бота в группы через @BotFather.")
    api("setMyCommands", commands=[{"command": cmd, "description": text} for cmd, text in COMMANDS])
    store = Store(path, me["username"])
    print(f"🪿 @{me['username']} на связи. Добавьте бота в группу и напишите /game.", flush=True)
    try:
        Runner(store, api).poll()
    finally:
        store.db.close()
