"""Plain text and inline keyboards for each stage of the game."""

import unicodedata

from .model import DECKS, RuleError

RULES = """🪿 Кто гусь?

В группе отправьте /game. Нажмите «Участвовать» и откройте бота в личке. Нужны хотя бы три игрока.

Один из вас — гусь. Ему придётся угадать число, остальные видят один и тот же вопрос. Каждый выбирает от 0 до числа игроков. Считайте всех, включая себя и гуся. «Я» в вопросе означает вас.

Проверьте число и нажмите «Подтвердить ответ». Пока вы не подтвердили выбор, его можно изменить.

Как только все подтвердят ответы, каждый игрок увидит вопрос и числа остальных. Объясните свой выбор и попробуйте вычислить гуся. Гусь тоже должен объяснить своё число!

В личке выберите другого игрока и нажмите «Подтвердить голос». Голоса тайные. После подтверждения изменить ответ или голос нельзя.

Если у гуся больше голосов, чем у любого другого игрока, угадавшие получают по очку. При ничьей за первое место или ошибке гусь получает два очка.

На каждый этап около трёх минут. В личке любой игрок может анонимно пропустить весь раунд без очков.

/status — состав или ход раунда
/score — счёт
/leave — выйти из игры
/help — правила

Ведущий управляет колодой и запуском в группе. /skip отменяет раунд, /kick 2 убирает игрока №2 из лобби, /stop завершает игру."""


def clean(text, limit=26):
    # Telegram names may include line breaks and directional overrides.
    text = "".join(c if not unicodedata.category(c).startswith("C") else " " for c in text)
    return " ".join(text.split())[:limit] or "Игрок"


def btn(room, text, action, arg=None):
    data = f"{room.key}.{room.rev}.{action}"
    if arg is not None:
        data += f".{arg}"
    return {"text": text, "callback_data": data}


def link(name, url):
    return {"text": name, "url": url}


def group_view(room, botname):
    private = link("💬 Открыть личку", f"https://t.me/{botname}?start={room.key}")
    total = len(room.players)
    if room.phase != "lobby":
        answering = room.phase == "answer"
        ready = sum((p.answer if answering else p.vote) is not None for p in room.players.values())
        stage = "Подтвердили ответ" if answering else "Проголосовали"
        details = "Свой ход можно найти в личке с ботом." if answering else answers(room)
        return (
            (f"🪿 Раунд {room.number}  ·  {stage} {ready} из {total}.\n\n{details}"),
            [[private], [btn(room, "Пропустить раунд", "skip")]],
        )

    names = ", ".join(p.name for p in list(room.players.values())[:12])
    if total > 12:
        names += f" и ещё {total - 12}"
    text = (
        f"🪿 Кто гусь?  ·  Ведущий — {room.host_name}\n\n"
        f"Игроков {total}  ·  {names or 'ждём первых участников'}\n"
        "Нажмите «Участвовать», затем «Старт» в личке. Ведущий вступает так же. "
        "Если личка не открылась, нажмите вторую кнопку.\n\n"
        "Ведущий отмечает одну или несколько колод. Для старта нужно 3 игрока. Правила в /help.\n\n"
        f"Выбрано колод — {len(room.decks)} · Доступно вопросов — {len(room.pool())}."
    )
    if "red" in room.decks:
        text += "\n\n🌶 Здесь шутят друг над другом. Любой игрок может анонимно пропустить раунд в личке."
    if "black" in room.decks:
        ready = sum(p.adult for p in room.players.values())
        text += (
            f"\n\n🔞 Подтвердили участие {ready} из {total}. "
            "Вопрос появится в группе только с согласия всех игроков. Настройки в личке."
        )
    colors = [btn(room, ("✓ " if c in room.decks else "") + label, "deck", c) for c, label in DECKS.items()]
    return text, [
        [btn(room, "🙋 Участвовать", "join"), private],
        colors[:2],
        colors[2:],
        *(
            [[btn(room, "Выбрать все · включая 18+", "deck", "all")]]
            if len(room.decks) < len(DECKS)
            else []
        ),
        [btn(room, f"▶️ Начать раунд {room.number + 1}", "begin")],
        [btn(room, "Состав и счёт", "scores"), btn(room, "Выйти", "leave")],
    ]


def profile(room, uid):
    text = (
        f"🪿 {room.title}\n{' · '.join(DECKS[c] for c in room.decks)}\n"
        "Выберите вариант для подбора вопросов. Бот не публикует ваш выбор. "
        "Специальные вопросы бывают только при совпадении у всей компании.\n"
        "В группе будут видны ваше имя и число, когда все ответят."
    )
    keys = [
        [btn(room, "Парень", "gender", "М"), btn(room, "Девушка", "gender", "Ж")],
        [btn(room, "Без указания пола", "gender", "А")],
    ]
    if uid in room.players:
        text += "\n\nВы в игре. Можно изменить выбор до начала раунда."
        if "black" in room.decks:
            if room.players[uid].adult:
                text += "\n🔞 Участие в колоде 18+ подтверждено. "
                text += (
                    "Вы разрешили показ вопроса в группе."
                    if room.players[uid].share_adult_card
                    else "Вопрос увидят только игроки в личке."
                )
                keys.append([btn(room, "Отозвать согласие", "consent", 0)])
            else:
                text += (
                    "\n\n🔞 В колоде есть интимные вопросы для взрослых. "
                    "Подтвердите участие, только если вам уже есть 18 и вы согласны играть. "
                    "Если все разрешат показ в группе, вопрос и ответы увидят и зрители. "
                    "Иначе вопрос получат все игроки в личке, а в группе будут только имена и числа."
                )
                keys.append([btn(room, "Мне есть 18 · Разрешаю показ в группе", "consent", "group")])
                keys.append([btn(room, "Мне есть 18 · Вопрос только в личке", "consent", 1)])
        keys.append([btn(room, "Выйти из игры", "leave")])
    return text, keys


def label(room, uid):
    return f"{list(room.players).index(uid) + 1}. {room.players[uid].name}"


def turn(room, uid, page=0):
    p = room.players[uid]
    count = len(room.players)
    header = f"🪿 {room.title}  ·  Раунд {room.number}\n\n"
    stop = [btn(room, "Пропустить раунд для всех", "pass")]
    if p.pending is not None:
        if room.phase == "answer":
            title = "Подтвердить ответ"
            prompt = f"Ваш ответ — {p.pending}"
            if uid != room.goose:
                prompt = f"{room.question}\n\n{prompt}"
        else:
            title = "Подтвердить голос"
            prompt = (
                f"Ваш кандидат — {label(room, p.pending)}\nОтвет игрока — {room.players[p.pending].answer}"
            )
        return header + prompt + "\n\nПосле подтверждения изменить выбор нельзя.", [
            [btn(room, "✅ " + title, "confirm", p.choice_id)],
            [btn(room, "↩️ Изменить", "change", p.choice_id)],
            stop,
        ]
    if room.phase == "answer":
        if p.answer is not None:
            return header + f"Вы ответили {p.answer}. Ждём остальных.", [stop]
        role = (
            "Вы — гусь! Вопроса у вас нет. Выберите правдоподобное число и не выдайте себя."
            if room.goose == uid
            else f"Вы знаете вопрос. Не выдавайте его!\n\n{room.question}"
        )
        text = header + role + f"\n\nВыберите число от 0 до {count} и подтвердите ответ. Учитывайте и себя."
        options = [(str(i), i) for i in range(count + 1)]
        action, width, size = "answer", 5, 20
    elif room.phase == "vote":
        header += f"❓ {room.question}\n\nВаш ответ — {p.answer}.\n"
        if p.vote is not None:
            return header + "Ваш голос принят. Ждём остальных.", [stop]
        text = header + "Обсудите ответы в группе. Затем выберите, кто гусь, и подтвердите голос."
        options = [
            (f"{i}. {player.name}  ·  {player.answer}", key)
            for i, (key, player) in enumerate(room.players.items(), 1)
            if key != uid
        ]
        action, width, size = "vote", 1, 10
    else:
        raise RuleError("Раунд закончился.")
    if not 0 <= page * size < len(options):
        raise RuleError("Такой страницы нет.")
    buttons = [btn(room, name, action, value) for name, value in options[page * size : (page + 1) * size]]
    keyboard = [buttons[i : i + width] for i in range(0, len(buttons), width)]
    pages = []
    if page > 0:
        pages.append(btn(room, "← Назад", "page", page - 1))
    if (page + 1) * size < len(options):
        pages.append(btn(room, "Ещё →", "page", page + 1))
    if pages:
        keyboard.append(pages)
    return text, keyboard + [stop]


def scores(room):
    ranking = sorted(enumerate(room.players.values(), 1), key=lambda x: -x[1].score)
    lines = [f"№{i}  {p.name}  ·  {p.score} очк." for i, p in ranking]
    return "\n".join(["🏆 Счёт", *(lines or ["Пока нет игроков."])])


def answers(room):
    lines = [f"{i}. {p.name}  —  {p.answer}" for i, p in enumerate(room.players.values(), 1)]
    return "\n".join(
        [
            f"🔎 Раунд {room.number}  ·  {DECKS[room.deck]}",
            "",
            f"❓ {room.question}" if room.public_card else "🔞 Вопрос отправлен всем игрокам в личку.",
            "",
            *lines,
            "",
            "Объясните, почему выбрали своё число. Чьё объяснение звучит подозрительно? Голосуйте в личке.",
        ]
    )


def result(room, caught, votes):
    lines = [
        f"🪿 Гусь — {label(room, room.goose)}",
        "Пойман! Угадавшим по очку." if caught else "Ускользнул! Гусю два очка.",
        "",
        room.question if room.public_card else "📩 Вопрос остался в личке.",
        "",
        "Голоса  ·  Общий счёт",
    ]
    for i, (uid, p) in enumerate(room.players.items(), 1):
        lines.append(f"{i}. {p.name}  —  {votes[uid]} 🗳  ·  {p.score} 🏆")
    return "\n".join(lines)


def chunks(text, limit=3500):
    """Split at line boundaries with room for Telegram's UTF-16 offsets."""
    chunk, size = [], 0
    for line in text.splitlines():
        length = len(line.encode("utf-16-le")) // 2 + 1
        if chunk and size + length > limit:
            yield "\n".join(chunk)
            chunk, size = [], 0
        chunk.append(line)
        size += length
    if chunk:
        yield "\n".join(chunk)
