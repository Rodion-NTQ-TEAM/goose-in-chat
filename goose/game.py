"""Translate Telegram updates into game transitions and outbound API requests."""

from __future__ import annotations

import time

from . import views as v
from .model import DECKS, IDLE, Room, RuleError


def number(raw):
    if not raw or len(raw) > 18 or not raw.isascii() or not raw.isdecimal():
        raise RuleError("Выберите вариант кнопкой.")
    return int(raw)


class Game:
    def __init__(self, username, rooms=()):
        self.username = username
        self.rooms = {r.key: r for r in rooms}
        self.begin()

    def begin(self, now=None):
        self.now = int(time.time()) if now is None else now
        self.out = []
        self.ack = None
        self.dirty = set()

    def send(self, chat, text, keys=None, *, room=None, kind="", edit=None, thread=None):
        parts = list(v.chunks(text))
        for i, body in enumerate(parts):
            params = {"chat_id": chat, "text": body, "link_preview_options": {"is_disabled": True}}
            if keys and i == len(parts) - 1:
                params["reply_markup"] = {"inline_keyboard": keys}
            if edit:
                params["message_id"] = edit
            else:
                params["protect_content"] = True
                if thread:
                    params["message_thread_id"] = thread
            self.out.append(
                {
                    "method": "editMessageText" if edit else "sendMessage",
                    "params": params,
                    "key": room.key if room else "",
                    "rev": room.rev if room else 0,
                    "kind": kind,
                }
            )

    def group(self, room, text, keys=None):
        self.send(room.chat, text, keys, thread=room.thread)

    def panel(self, room):
        self.send(
            room.chat,
            *v.group_view(room, self.username),
            room=room,
            kind="panel",
            edit=room.panel,
            thread=room.thread,
        )

    def personal(self, room, uid, edit=None, page=0):
        if room.phase == "lobby":
            if uid not in room.players and uid not in room.waiting:
                raise RuleError("Нажмите «Участвовать» в группе.")
            self.send(uid, *v.profile(room, uid), room=room, kind="profile", edit=edit)
        elif uid in room.players:
            self.send(uid, *v.turn(room, uid, page), room=room, kind="turn", edit=edit)
        else:
            raise RuleError("Дождитесь следующего раунда.")

    def changed(self, room):
        self.dirty.add(room.key)
        if room.phase == "lobby":
            room.expires = self.now + IDLE

    def close(self, room, reason=None):
        if reason:
            self.group(room, f"{reason}\n\n{v.scores(room)}")
        del self.rooms[room.key]
        self.dirty.add(room.key)

    def cancel(self, room, reason):
        room.reset(self.now)
        self.changed(room)
        self.group(room, reason + " Очки не меняются.")
        self.panel(room)

    def expire(self):
        for room in list(self.rooms.values()):
            if room.expires > self.now:
                continue
            if room.phase == "lobby":
                self.close(room, "Лобби закрыто после 12 часов без игры.")
            else:
                self.cancel(room, "Время вышло. Раунд пропущен.")

    def remove(self, room, uid):
        if uid not in room.players:
            raise RuleError("Игрока нет в списке.")
        del room.players[uid]
        if uid in room.waiting:
            room.waiting.remove(uid)
        self.changed(room)
        if room.phase != "lobby":
            self.cancel(room, "Состав изменился. Раунд отменён.")
        else:
            self.panel(room)

    def find(self, chat):
        return next((room for room in self.rooms.values() if room.chat == chat), None)

    def handle(self, update, now=None):
        self.begin(now)
        self.expire()
        if "callback_query" in update:
            cb = update["callback_query"]
            self.ack = {"callback_query_id": cb["id"]}
            try:
                self.callback(cb)
            except RuleError as error:
                self.ack.update(text=str(error), show_alert=True)
        elif "message" in update:
            msg = update["message"]
            try:
                self.message(msg)
            except RuleError as error:
                self.send(
                    msg["chat"]["id"],
                    str(error),
                    thread=msg.get("message_thread_id") if msg.get("is_topic_message") else None,
                )
        elif "my_chat_member" in update:
            change = update["my_chat_member"]
            if change["new_chat_member"]["status"] in {"left", "kicked"}:
                room = self.find(change["chat"]["id"])
                if room:
                    self.close(room)

    def message(self, msg):
        chat = msg["chat"]["id"]
        room = self.find(chat)
        if "left_chat_member" in msg and room:
            uid = msg["left_chat_member"]["id"]
            if uid == room.host:
                self.close(room, "Ведущий вышел из чата. Новая игра — /game.")
            elif uid in room.players:
                self.remove(room, uid)
            elif uid in room.waiting:
                room.waiting.remove(uid)
                self.changed(room)
            return
        user = msg.get("from", {})
        if user.get("is_bot") or not user.get("id") or "sender_chat" in msg:
            return
        uid = user["id"]
        words = msg.get("text", "").strip().split()
        if not words:
            return
        cmd, _, target = words[0].lower().partition("@")
        if target and target != self.username.lower():
            return
        arg = words[1] if len(words) == 2 else ""
        if msg["chat"]["type"] == "private":
            if cmd.isdecimal() and (len(words) != 1 or target):
                raise RuleError("Отправьте одно число или воспользуйтесь кнопками.")
            return self.private(cmd, arg, uid)
        if msg["chat"]["type"] not in {"group", "supergroup"}:
            return
        thread = msg.get("message_thread_id") if msg.get("is_topic_message") else None
        if cmd in {"/rules", "/help", "/start"}:
            self.send(chat, v.RULES, thread=thread)
            return
        if cmd in {"/game", "/goose"} and not room:
            room = Room(
                chat,
                v.clean(msg["chat"]["title"], 45),
                uid,
                v.clean(user["first_name"]),
                self.now + IDLE,
                thread,
            )
            self.rooms[room.key] = room
            self.changed(room)
            self.panel(room)
            return
        if cmd not in {
            "/game",
            "/goose",
            "/status",
            "/score",
            "/leave",
            "/kick",
            "/stop",
            "/skip",
            "/next",
        }:
            return
        if not room:
            raise RuleError("Пока нет игры. Напишите /game в группе.")
        if cmd in {"/game", "/goose", "/status"}:
            self.group(room, *v.group_view(room, self.username))
        elif cmd == "/score":
            self.group(room, v.scores(room))
        elif cmd == "/leave":
            self.remove(room, uid)
        else:
            room.require(uid, host=True)
            if cmd == "/stop":
                self.close(room, "Игра завершена. Новая партия — /game.")
            elif cmd == "/next":
                self.start(room, uid)
            elif cmd == "/skip":
                self.skip(room)
            elif cmd == "/kick":
                room.require(uid, phase="lobby")
                index = number(arg) if arg else 0
                if not 1 <= index <= len(room.players):
                    raise RuleError("Узнайте номер в /score и напишите, например, /kick 2.")
                self.remove(room, list(room.players)[index - 1])

    def private(self, cmd, arg, uid):
        rooms = [r for r in self.rooms.values() if uid in r.players or uid in r.waiting]
        if cmd in {"/start", "/status", "/resume"}:
            if arg:
                rooms = [r for r in rooms if r.key == arg]
                if not rooms:
                    raise RuleError(
                        "Нажмите «Участвовать» в групповом чате. Если лобби закрыто, дождитесь новой игры."
                    )
            if rooms:
                for r in rooms:
                    self.personal(r, uid)
                return
        elif cmd.isdecimal():
            answering = [r for r in rooms if r.phase == "answer"]
            if len(answering) != 1:
                raise RuleError(
                    "Для нужной игры выберите число на кнопке. Вернуть кнопки можно через /status."
                )
            self.select(answering[0], uid, "answer", number(cmd))
            return
        elif not cmd.startswith("/"):
            raise RuleError("Используйте кнопки. Чтобы вернуть текущий ход, отправьте /status.")
        self.send(
            uid, v.RULES, [[v.link("Добавить в группу", f"https://t.me/{self.username}?startgroup=play")]]
        )

    def callback(self, cb):
        parts = cb.get("data", "").split(".")
        msg = cb.get("message")
        if len(parts) not in {3, 4} or not msg or cb["from"].get("is_bot"):
            raise RuleError("Эта кнопка недоступна.")
        key, rev, action = parts[:3]
        value = parts[3] if len(parts) == 4 else ""
        room = self.rooms.get(key)
        if not room or str(room.rev) != rev:
            raise RuleError("Кнопка устарела. Текущий ход можно найти через /status.")
        uid = cb["from"]["id"]
        chat = msg["chat"]["id"]
        mid = msg["message_id"]
        private = msg["chat"]["type"] == "private" and chat == uid
        if not private and chat != room.chat:
            raise RuleError("Откройте игру в исходном чате.")
        if action == "leave":
            self.remove(room, uid)
            self.ack["text"] = "Вы вышли из игры."
            return
        if not private:
            if action == "join":
                room.require(uid, phase="lobby")
                if uid not in room.players and uid not in room.waiting:
                    room.waiting.append(uid)
                self.changed(room)
                self.ack["url"] = f"https://t.me/{self.username}?start={room.key}"
            elif action == "scores":
                self.group(room, v.scores(room))
            elif action == "deck":
                had_adult = "black" in room.decks
                room.choose(uid, value)
                self.changed(room)
                self.panel(room)
                self.ack["text"] = (
                    f"Выбрано колод — {len(room.decks)}. Доступно вопросов — {len(room.pool())}."
                )
                if not had_adult and "black" in room.decks:
                    for player, profile in room.players.items():
                        if not profile.adult:
                            self.personal(room, player)
            elif action == "begin":
                self.start(room, uid)
            elif action == "skip":
                room.require(uid, host=True)
                self.skip(room)
            else:
                raise RuleError("Личные действия доступны только в диалоге с ботом.")
            return

        if action == "gender":
            room.join(uid, v.clean(cb["from"]["first_name"]), value)
            self.changed(room)
            self.personal(room, uid, mid)
            self.panel(room)
            self.ack["text"] = "Вы в игре!"
            return
        if uid not in room.players:
            raise RuleError("Сначала вступите в игру.")
        if (
            action == "consent"
            and room.phase == "lobby"
            and "black" in room.decks
            and value in {"0", "1", "group"}
        ):
            room.players[uid].adult = value != "0"
            room.players[uid].share_adult_card = value == "group"
            self.changed(room)
            self.personal(room, uid, mid)
            self.panel(room)
        elif action == "page" and room.phase in {"answer", "vote"}:
            self.personal(room, uid, mid, number(value))
        elif action == "pass":
            self.skip(room)
        elif action in {"answer", "vote"}:
            self.select(room, uid, action, number(value), mid)
        elif action in {"change", "confirm"}:
            self.decide(room, uid, number(value), mid, confirm=action == "confirm")
        else:
            raise RuleError("Сейчас эта кнопка недоступна.")

    def start(self, room, uid):
        room.start(uid, self.now)
        self.changed(room)
        self.group(
            room,
            f"🪿 Раунд {room.number}  ·  {' · '.join(DECKS[c] for c in room.decks)}\n"
            f"В игре {len(room.players)}. Проверьте личку. У одного из вас нет вопроса!\n"
            "Как только все подтвердят ответы, каждый увидит вопрос и числа. Ход игры — /status.",
        )
        for player in room.players:
            self.personal(room, player)

    def skip(self, room):
        if room.phase == "lobby":
            raise RuleError("Сейчас нет активного раунда.")
        self.cancel(room, "Раунд пропущен.")

    def select(self, room, uid, action, value, mid=None):
        room.select(uid, action, value)
        self.changed(room)
        self.personal(room, uid, mid)

    def decide(self, room, uid, choice_id, mid, *, confirm):
        ready = room.decide(uid, choice_id, confirm=confirm)
        self.changed(room)
        if not confirm:
            self.personal(room, uid, mid)
            return
        if room.phase == "answer":
            value = room.players[uid].answer
            self.ack["text"] = f"Ответ принят · {value}"
            self.send(uid, f"✅ {room.title}  ·  Ваш ответ — {value}.", edit=mid)
            if not ready:
                return
            room.advance("vote", self.now)
            self.group(
                room,
                v.answers(room),
                [[v.link("🗳 К голосованию", f"https://t.me/{self.username}?start={room.key}")]],
            )
            for player in room.players:
                self.personal(room, player)
        else:
            self.ack["text"] = "Ваш голос принят."
            self.send(
                uid, f"🗳 {room.title}  ·  Голос принят. Итоги будут в группе.\n\n{room.question}", edit=mid
            )
            if ready:
                caught, votes = room.score_round()
                self.group(room, v.result(room, caught, votes))
                room.reset(self.now)
                self.panel(room)
