"""Rules and saved game state. No Telegram dependencies."""

from __future__ import annotations

import random
import secrets
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

DECKS = {"white": "⚪ Знакомые", "grey": "🩶 Компания", "black": "⚫ Друзья 18+"}
MIN_PLAYERS = 3
IDLE = 12 * 3600
STAGE = 180
RANDOM = random.SystemRandom()
QUESTIONS = Path(__file__).resolve().parent.parent / "questions"


def load_decks(path=QUESTIONS):
    decks = {}
    seen = set()
    for color, expected in (("white", 100), ("grey", 50), ("black", 50)):
        cards = []
        lines = (path / f"{color}.txt").read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines, 1):
            tag, _, question = line.partition("|")
            normalized = " ".join(question.casefold().replace("ё", "е").split())
            if (
                tag not in {"А", "М", "Ж"}
                or not question.endswith("?")
                or question.count("?") != 1
                or len(question) > 240
                or "скольк" not in normalized
                or normalized in seen
            ):
                raise ValueError(f"{color}, строка {i}. Ошибка формата или повтор")
            seen.add(normalized)
            cards.append((tag, question))
        if len(cards) != expected or {t for t, _ in cards} != {"А", "М", "Ж"}:
            raise ValueError(f"Проверьте размер и состав колоды {color}")
        decks[color] = cards
    return decks


CARDS = load_decks()


class RuleError(ValueError):
    """Message safe to show to the player."""


@dataclass
class Player:
    name: str
    gender: str
    adult: bool = False
    score: int = 0
    answer: int | None = None
    vote: int | None = None


@dataclass
class Room:
    chat: int
    title: str
    host: int
    host_name: str
    expires: int
    thread: int | None = None
    key: str = field(default_factory=lambda: secrets.token_urlsafe(8))
    deck: str = "white"
    phase: str = "lobby"
    rev: int = 1
    number: int = 0
    players: dict[int, Player] = field(default_factory=dict)
    waiting: list[int] = field(default_factory=list)
    used: dict[str, list[str]] = field(default_factory=dict)
    question: str = ""
    goose: int | None = None
    panel: int | None = None

    @classmethod
    def restore(cls, row):
        return cls(**{**row, "players": {int(k): Player(**p) for k, p in row["players"].items()}})

    def snapshot(self):
        return asdict(self)

    def require(self, uid, *, host=False, phase=None):
        if host and uid != self.host:
            raise RuleError("Этой кнопкой управляет ведущий.")
        if phase and self.phase != phase:
            raise RuleError("Этап уже сменился. Откройте /status.")

    def join(self, uid, name, gender):
        self.require(uid, phase="lobby")
        if uid not in self.waiting and uid not in self.players:
            raise RuleError("Сначала нажмите «Участвовать» в групповом чате.")
        if gender not in {"А", "М", "Ж"}:
            raise RuleError("Выберите вариант кнопкой.")
        if uid in self.waiting:
            self.waiting.remove(uid)
        if uid in self.players:
            self.players[uid].gender = gender
        else:
            self.players[uid] = Player(name, gender)

    def choose(self, uid, color):
        self.require(uid, host=True, phase="lobby")
        if color not in DECKS or self.deck == color:
            raise RuleError("Выберите другую колоду.")
        self.deck = color
        for p in self.players.values():
            p.adult = False
        self.rev += 1

    def pool(self):
        genders = {p.gender for p in self.players.values()}
        return [q for tag, q in CARDS[self.deck] if tag == "А" or genders == {tag}]

    def advance(self, phase, now):
        self.phase = phase
        self.rev += 1
        self.panel = None
        # Allow extra time for the bot's outgoing queue in large groups.
        self.expires = now + (IDLE if phase == "lobby" else STAGE + len(self.players) // 10)

    def start(self, uid, now, rng=RANDOM):
        self.require(uid, host=True, phase="lobby")
        if len(self.players) < MIN_PLAYERS:
            raise RuleError("Нужно хотя бы три игрока. Ведущий тоже может присоединиться.")
        if self.deck == "black" and any(not p.adult for p in self.players.values()):
            raise RuleError("Нужно согласие всех участников в личке. Можно выбрать другую колоду.")
        pool = self.pool()
        used = self.used.setdefault(self.deck, [])
        available = [q for q in pool if q not in used]
        if not available:
            last = used[-1]
            used.clear()
            available = [q for q in pool if q != last]
        self.question = rng.choice(available)
        used.append(self.question)
        self.goose = rng.choice(list(self.players))
        self.number += 1
        self.waiting.clear()
        self.advance("answer", now)

    def respond(self, uid, value):
        self.require(uid, phase="answer")
        if uid not in self.players or not 0 <= value <= len(self.players):
            raise RuleError(f"Выберите число от 0 до {len(self.players)}.")
        if self.players[uid].answer is not None:
            raise RuleError("Ваш ответ уже принят.")
        self.players[uid].answer = value
        return all(p.answer is not None for p in self.players.values())

    def vote(self, uid, target):
        self.require(uid, phase="vote")
        if uid not in self.players or target not in self.players or uid == target:
            raise RuleError("Выберите другого игрока.")
        if self.players[uid].vote is not None:
            raise RuleError("Ваш голос уже принят.")
        self.players[uid].vote = target
        return all(p.vote is not None for p in self.players.values())

    def score_round(self):
        if self.phase != "vote" or any(p.vote is None for p in self.players.values()):
            raise RuleError("Ещё не все проголосовали.")
        votes = Counter(p.vote for p in self.players.values())
        top = max(votes.values())
        leaders = [uid for uid, count in votes.items() if count == top]
        caught = leaders == [self.goose]
        if caught:
            for p in self.players.values():
                if p.vote == self.goose:
                    p.score += 1
        else:
            self.players[self.goose].score += 2
        return caught, votes

    def reset(self, now):
        self.question, self.goose = "", None
        for p in self.players.values():
            p.answer = p.vote = None
        self.advance("lobby", now)
