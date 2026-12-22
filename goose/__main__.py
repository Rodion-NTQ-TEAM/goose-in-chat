import argparse
import getpass
import os
import re
import sys
from pathlib import Path

from .telegram import APIError, run


def main():
    parser = argparse.ArgumentParser(description="Кто гусь? Бот для групп Telegram")
    parser.add_argument("--db", type=Path, default=Path("data/game.sqlite3"))
    parser.add_argument("--demo", action="store_true", help="Локальный стол без Telegram")
    args = parser.parse_args()
    if args.demo:
        from .demo import demo

        demo()
        return 0
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token and sys.stdin.isatty():
        token = getpass.getpass("Вставьте токен от @BotFather (ввод скрыт) и нажмите Enter: ").strip()
    if not re.fullmatch(r"[0-9]{5,16}:[A-Za-z0-9_-]{20,100}", token):
        print("Нужен токен Telegram. Задайте BOT_TOKEN или запустите в терминале.", file=sys.stderr)
        return 2
    os.umask(0o077)
    args.db.parent.mkdir(exist_ok=True, parents=True)
    try:
        run(token, args.db)
    except APIError as exc:
        print(
            {
                401: "Telegram отклонил токен. Проверьте его в @BotFather.",
                409: "Этот бот уже запущен. Остановите второй процесс.",
            }.get(exc.code, f"Telegram не ответил при запуске. Код {exc.code}."),
            file=sys.stderr,
        )
        return 1
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nИгра сохранена.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
