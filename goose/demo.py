"""A local pass-and-play table. Same rules and deck, no Telegram credentials."""

from __future__ import annotations

import argparse
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from .model import CARDS, DECKS, Player, Room, RuleError
from .views import clean


class Table:
    def __init__(self):
        self.room = Room(-1, "За одним столом", 1, "Ведущий", 0)
        self.room.players = {
            i: Player(name, "А") for i, name in enumerate(("Аня", "Макс", "Лера", "Саша"), 1)
        }
        self.seat = 1
        self.open = False
        self.step = 0
        self.panel = "lobby"
        self.result = {}

    def state(self):
        r = self.room
        state = {
            "step": self.step,
            "panel": self.panel,
            "seat": self.seat,
            "open": self.open,
            "decks": r.decks,
            "round": r.number,
            "people": [{"name": p.name, "gender": p.gender, "score": p.score} for p in r.players.values()],
        }
        if self.panel == "lobby":
            state["sizes"] = {
                c: {tag: sum(t == tag for t, _ in cards) for tag in "АМЖ"} for c, cards in CARDS.items()
            }
        if self.panel == "answer" and self.open:
            state["card"] = None if self.seat == r.goose else r.question
        if self.open and r.players[self.seat].pending is not None:
            state["pending"] = r.players[self.seat].pending
        if self.panel in {"discuss", "vote", "result"}:
            state["question"] = r.question
            state["answers"] = [p.answer for p in r.players.values()]
        if self.panel == "result":
            state.update(self.result)
        return state

    def begin(self, data):
        people = data["people"]
        selected = data.get("decks", [data.get("deck")])
        if (
            not 3 <= len(people) <= 12
            or not isinstance(selected, list)
            or not selected
            or any(c not in DECKS for c in selected)
            or len(set(selected)) != len(selected)
        ):
            raise RuleError("Проверьте состав и колоду.")
        new = {}
        for uid, item in enumerate(people, 1):
            if not item["name"].strip() or item["gender"] not in {"А", "М", "Ж"}:
                raise RuleError("Заполните имена и состав.")
            new[uid] = Player(clean(item["name"], 20), item["gender"])
        r = self.room
        if [p.name for p in new.values()] == [p.name for p in r.players.values()]:
            for uid, p in new.items():
                p.score = r.players[uid].score
        r.players = new
        r.decks = [c for c in DECKS if c in selected]
        if "black" in r.decks:
            self.panel = "consent"
        else:
            r.start(1, 0)
            self.panel = "answer"

    def act(self, data):
        if data.get("step") != self.step:
            raise RuleError("Ход уже сделан. Обновите страницу.")
        action = data["action"]
        r = self.room
        if self.panel == "lobby" and action == "begin":
            self.begin(data)
        elif action == "reset":
            r.reset(0)
            self.seat, self.open, self.panel = 1, False, "lobby"
            self.result = {}
        elif self.panel == "consent" and action == "consent":
            r.players[self.seat].adult = True
            if self.seat == len(r.players):
                r.start(1, 0)
                self.seat, self.panel = 1, "answer"
            else:
                self.seat += 1
        elif self.panel in {"answer", "vote"} and not self.open and action == "show":
            self.open = True
        elif self.panel == "discuss" and action == "discuss":
            self.panel = "vote"
        elif self.open and action == self.panel and action in {"answer", "vote"}:
            r.select(self.seat, action, int(data["value"]))
        elif self.open and action == "change":
            r.decide(self.seat, r.players[self.seat].choice_id, confirm=False)
        elif self.open and action == "confirm":
            ready = r.decide(self.seat, r.players[self.seat].choice_id, confirm=True)
            if not ready:
                self.seat += 1
            elif self.panel == "answer":
                r.advance("vote", 0)
                self.seat, self.panel = 1, "discuss"
            else:
                caught, votes = r.score_round()
                self.result = {
                    "goose": r.goose,
                    "caught": caught,
                    "votes": [votes[uid] for uid in r.players],
                }
                self.seat, self.panel = 1, "result"
            self.open = False
        else:
            raise RuleError("Сейчас нужен другой ход.")
        self.step += 1


def table_server(port=0):
    table = Table()
    lock = Lock()
    html = Path(__file__).with_name("table.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, data, mime="application/json", status=200):
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.send_header(
                "Content-Security-Policy", "default-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
            )
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host") != host:
                self.send_error(403)
            elif self.path == "/":
                self.respond(html, "text/html")
            elif self.path == "/state":
                with lock:
                    state = table.state()
                self.respond(json.dumps(state).encode())
            else:
                self.send_error(404)

        def do_POST(self):
            if (
                self.path != "/action"
                or self.headers.get("Host") != host
                or self.headers.get("Origin") != "http://" + host
                or self.headers.get_content_type() != "application/json"
            ):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 1 <= size <= 8192:
                    raise ValueError
                data = json.loads(self.rfile.read(size))
                with lock:
                    table.act(data)
                    state = table.state()
                self.respond(json.dumps(state).encode())
            except RuleError as exc:
                self.respond(json.dumps({"error": str(exc)}).encode(), status=400)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                self.send_error(400)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    host = f"127.0.0.1:{server.server_port}"
    return server


def demo(port=0, browser=True):
    with table_server(port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Локальная игра — {url}\nОстановить — Ctrl+C", flush=True)
        if browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    demo(args.port, browser=False)
