"""Rules and saved game state. No Telegram dependencies."""

from __future__ import annotations

import random
import secrets
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

DECKS = {"white": "⚪ Знакомые", "grey": "🩶 Компания", "red": "🔴 Провокации", "black": "⚫ Друзья 18+"}
MIN_PLAYERS = 3
IDLE = 12 * 3600
STAGE = 180
RANDOM = random.SystemRandom()
QUESTIONS = Path(__file__).resolve().parent.parent / "questions"


def load_decks(path=QUESTIONS):
    decks = {}
    seen = set()
    for color, expected in (("white", 100), ("grey", 50), ("black", 50), ("red", 50)):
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
        tags = {"А"} if color == "red" else {"А", "М", "Ж"}
        if len(cards) != expected or {t for t, _ in cards} != tags:
            raise ValueError(f"Проверьте размер и состав колоды {color}")
        decks[color] = cards
    return decks


if QUESTIONS.is_dir():
    CARDS = load_decks()
else:
    from .embedded import CARDS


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
    pending: int | None = None
    choice_id: int = 0
    share_adult_card: bool = False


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
    decks: list[str] = field(default_factory=list)

    def __post_init__(self):
        # Older saved games contain only the current card's deck.
        if not self.decks:
            self.decks = [self.deck]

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
        if color == "all":
            selected = set(DECKS)
        elif color in DECKS:
            selected = set(self.decks) ^ {color}
        else:
            raise RuleError("Неизвестная колода.")
        if not selected:
            raise RuleError("Оставьте хотя бы одну колоду. Сначала включите другую.")
        if selected == set(self.decks):
            raise RuleError("Уже выбраны все колоды.")
        if ("black" in selected) != ("black" in self.decks):
            # Retire consent buttons when the adult deck changes. Other toggles
            # can arrive together before Telegram refreshes the lobby.
            self.rev += 1
            for p in self.players.values():
                p.adult = False
                p.share_adult_card = False
        self.decks = [c for c in DECKS if c in selected]

    @property
    def public_card(self):
        private = "black" in self.decks if self.phase == "lobby" else self.deck == "black"
        return (
            not private
            or bool(self.players)
            and all(p.adult and p.share_adult_card for p in self.players.values())
        )

    def pool(self):
        genders = {p.gender for p in self.players.values()}
        return [(c, q) for c in self.decks for tag, q in CARDS[c] if tag == "А" or genders == {tag}]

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
        if "black" in self.decks and any(not p.adult for p in self.players.values()):
            raise RuleError("Нужно согласие всех участников в личке. Можно отключить колоду 18+.")
        pool = self.pool()
        used = {q for c in self.decks for q in self.used.get(c, [])}
        available = [card for card in pool if card[1] not in used]
        if not available:
            # Keep history for disabled decks and currently filtered cards.
            eligible = {q for _, q in pool}
            last = {self.used[c][-1] for c in self.decks}
            for c in self.decks:
                self.used[c] = [q for q in self.used[c] if q not in eligible]
            available = [card for card in pool if card[1] not in last]
        self.deck, self.question = rng.choice(available)
        self.used.setdefault(self.deck, []).append(self.question)
        self.goose = rng.choice(list(self.players))
        self.number += 1
        self.waiting.clear()
        self.advance("answer", now)

    def select(self, uid, action, value):
        self.require(uid, phase=action)
        if uid not in self.players or action not in {"answer", "vote"}:
            raise RuleError("Этот ход недоступен.")
        player = self.players[uid]
        if player.pending is not None:
            raise RuleError("Уже есть выбор. Подтвердите его или нажмите «Изменить».")
        if action == "answer":
            if player.answer is not None:
                raise RuleError("Ваш ответ уже принят.")
            if not 0 <= value <= len(self.players):
                raise RuleError(f"Выберите число от 0 до {len(self.players)}.")
        else:
            if player.vote is not None:
                raise RuleError("Ваш голос уже принят.")
            if value not in self.players or value == uid:
                raise RuleError("Выберите другого игрока.")
        player.pending = value
        player.choice_id += 1

    def decide(self, uid, choice_id, *, confirm):
        """Only the current selection can be confirmed, even after reselecting the same value."""
        player = self.players.get(uid)
        if not player or player.pending is None or player.choice_id != choice_id:
            raise RuleError("Этот выбор уже неактуален. Верните свой ход через /status.")
        value, player.pending = player.pending, None
        if not confirm:
            return False
        if self.phase == "answer":
            player.answer = value
            return all(p.answer is not None for p in self.players.values())
        player.vote = value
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
            p.pending = p.answer = p.vote = None
        self.advance("lobby", now)
