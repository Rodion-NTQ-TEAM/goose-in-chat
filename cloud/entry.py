"""Telegram webhook. One SQLite-backed Durable Object per bot."""

import asyncio
import json
import time
from urllib.parse import urlsplit

from workers import DurableObject, Response, WorkerEntrypoint, fetch

from goose.game import Game
from goose.model import CARDS, Room


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        path = urlsplit(request.url).path
        secret = getattr(self.env, "WEBHOOK_SECRET", "")
        if path == "/health" and request.method == "GET":
            return Response.json(
                {
                    "cards": sum(map(len, CARDS.values())),
                    "configured": bool(secret),
                    "deployment": getattr(self.env, "DEPLOY_ID", ""),
                }
            )
        if path != "/telegram" or request.method != "POST":
            return Response("Not found", status=404)
        if not secret or request.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
            return Response("Forbidden", status=403)
        body = await request.text()
        obj = self.env.BOT
        return await obj.get(obj.idFromName(self.env.BOT_USERNAME)).fetch(
            request.url, method="POST", body=body
        )


async def send(token, task):
    try:
        response = await fetch(
            f"https://api.telegram.org/bot{token}/{task['method']}",
            method="POST",
            headers={"Content-Type": "application/json"},
            body=json.dumps(task["params"]),
        )
        return json.loads(await response.text())
    except Exception:
        return {"error_code": 503}


class GooseBot(DurableObject):
    def load(self):
        raw = self.ctx.storage.kv.get("state")
        data = json.loads(raw) if raw else {"rooms": [], "seen": [], "queue": [], "seq": 0}
        game = Game(self.env.BOT_USERNAME, [Room.restore(row) for row in data["rooms"]])
        return game, data

    async def save(self, game, data):
        queue = data["queue"]
        for item in game.out:
            if item["kind"] == "panel":
                queue[:] = [q for q in queue if q["kind"] != "panel" or q["key"] != item["key"]]
            data["seq"] += 1
            queue.append(dict(item, id=data["seq"], due=0, attempts=0))
        queue[:] = [
            q
            for q in queue
            if not q["key"] or (q["key"] in game.rooms and q["rev"] == game.rooms[q["key"]].rev)
        ]
        data["rooms"] = [r.snapshot() for r in game.rooms.values()]
        self.ctx.storage.kv.put("state", json.dumps(data, ensure_ascii=False))
        times = [r.expires * 1000 for r in game.rooms.values()]
        first = {}
        for q in queue:
            first.setdefault(q["params"]["chat_id"], q["due"])
        times.extend(first.values())
        if times:
            await self.ctx.storage.setAlarm(max(int(time.time() * 1000) + 5, min(times)))
        else:
            await self.ctx.storage.deleteAlarm()

    async def fetch(self, request):
        update = json.loads(await request.text())
        game, data = self.load()
        if update["update_id"] in data["seen"]:
            return Response("ok")
        game.handle(update)
        data["seen"] = (data["seen"] + [update["update_id"]])[-256:]
        await self.save(game, data)
        if game.ack:
            return Response.json({"method": "answerCallbackQuery", **game.ack})
        return Response("ok")

    async def alarm(self):
        game, data = self.load()
        game.expire()
        if game.dirty:
            await self.save(game, data)
            return
        now = int(time.time() * 1000)
        first = {}
        for item in data["queue"]:
            first.setdefault(item["params"]["chat_id"], item)
        batch = [q for q in first.values() if q["due"] <= now][:6]
        if not batch:
            await self.save(game, data)
            return
        results = await asyncio.gather(*(send(self.env.BOT_TOKEN, q) for q in batch))
        # Updates can arrive during an outgoing HTTP request. Merge by delivery ID.
        game, data = self.load()
        delivered = {task["id"]: result for task, result in zip(batch, results, strict=True)}
        now = int(time.time() * 1000)
        remaining = []
        cooldown = {}
        for task in data["queue"]:
            chat = task["params"]["chat_id"]
            if task["id"] not in delivered:
                task["due"] = max(task["due"], cooldown.get(chat, 0))
                remaining.append(task)
                continue
            result = delivered[task["id"]]
            room = game.rooms.get(task["key"])
            code = result.get("error_code", 0)
            cooldown[chat] = now + (3050 if chat < 0 else 1050)
            if result.get("ok"):
                if room and task["kind"] == "panel":
                    room.panel = result["result"]["message_id"]
            elif "message is not modified" in result.get("description", "").lower():
                continue
            elif (code == 429 or code >= 500) and task["attempts"] < 5:
                delay = result.get("parameters", {}).get("retry_after", 2 ** task["attempts"])
                task["due"] = now + 1000 * max(1, delay)
                task["attempts"] += 1
                remaining.append(task)
            elif room and task["rev"] == room.rev:
                if task["kind"] == "turn":
                    game.cancel(
                        room, "Не удалось доставить личное сообщение. Проверьте /start. Раунд отменён."
                    )
                elif task["kind"] == "panel" and room.panel:
                    room.panel = None
                    game.panel(room)
        data["queue"] = remaining
        await self.save(game, data)
