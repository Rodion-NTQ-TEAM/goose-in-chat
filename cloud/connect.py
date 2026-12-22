"""Connect the deployed Worker to Telegram without putting the bot token in shell history."""

import argparse
import getpass
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


def health(base):
    request = Request(
        base + "/health",
        headers={
            "User-Agent": "GooseInChat/1.0 (+https://github.com/Rodion-NTQ-TEAM/goose-in-chat)",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=10) as response:
        if response.geturl() != base + "/health":
            raise ValueError("Unexpected redirect")
        status = json.load(response)
        if not isinstance(status, dict):
            raise ValueError("Invalid Worker status")
        return status


def connect(api, base, token, username):
    try:
        status = health(base)
    except HTTPError as exc:
        raise SystemExit(
            f"Cloudflare вернул HTTP {exc.code} для {base}/health. Проверьте доступ к Worker."
        ) from None
    except OSError:
        raise SystemExit(f"Не удалось подключиться к {base}/health. Проверьте сеть и адрес.") from None
    except ValueError:
        raise SystemExit("Вместо статуса игры получен неожиданный ответ. Проверьте адрес Worker.") from None
    from goose.model import CARDS

    expected = sum(map(len, CARDS.values()))
    if status.get("cards") != expected:
        raise SystemExit(f"Ожидалось {expected} вопросов. Проверьте адрес и обновите Worker.")
    hook = base + "/telegram"
    previous = api("getWebhookInfo").get("url")
    if previous and previous != hook:
        raise SystemExit("У бота другой webhook. Сначала отключите его на прежнем хостинге.")
    secret = secrets.token_urlsafe(32)
    marker = secrets.token_hex(12)
    settings = dict(BOT_TOKEN=token, BOT_USERNAME=username, WEBHOOK_SECRET=secret, DEPLOY_ID=marker)
    subprocess.run(
        ["node", "node_modules/wrangler/bin/wrangler.js", "secret", "bulk"],
        cwd=HERE,
        input=json.dumps(settings).encode(),
        check=True,
    )
    for _ in range(24):
        try:
            status = health(base)
            if status.get("deployment") == marker and status.get("configured"):
                break
        except (OSError, ValueError):
            pass
        time.sleep(3)
    else:
        raise SystemExit("Worker не подтвердил обновление. Проверьте адрес и повторите подключение.")
    from goose.telegram import COMMANDS

    api("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])
    api(
        "setWebhook",
        url=hook,
        secret_token=secret,
        max_connections=1,
        allowed_updates=["message", "callback_query", "my_chat_member"],
    )
    if api("getWebhookInfo").get("url") != hook:
        raise SystemExit("Telegram не подтвердил адрес. Проверьте подключение.")
    print(f"Готово! Добавьте @{username} в группу и отправьте /game@{username}")


def main():
    from goose.telegram import APIError, Telegram

    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--disconnect", action="store_true")
    args = parser.parse_args()
    base = ""
    if not args.status:
        base = input("Адрес Worker https://goose-in-chat.ваш-поддомен.workers.dev \n> ").strip().rstrip("/")
        if not re.fullmatch(r"https://goose-in-chat\.[a-z0-9-]+\.workers\.dev", base):
            raise SystemExit("Введите HTTPS-адрес Worker без /health и /telegram.")
    if not sys.stdin.isatty():
        raise SystemExit("Откройте интерактивный терминал.")
    token = getpass.getpass("Токен от BotFather (ввод скрыт) > ").strip()
    if not re.fullmatch(r"\d{5,16}:[a-zA-Z0-9_-]{20,100}", token):
        raise SystemExit("Проверьте формат токена.")
    api = Telegram(token)
    try:
        me = api("getMe")
        print("Бот @" + me["username"])
        if args.status:
            info = api("getWebhookInfo")
            print("Webhook", "включён" if info.get("url") else "отключён")
            print("Ожидают доставки", info["pending_update_count"])
            print("Последняя ошибка", info.get("last_error_message", "нет"))
        elif args.disconnect:
            if api("getWebhookInfo").get("url") != base + "/telegram":
                raise SystemExit("У этого бота другой адрес или webhook уже отключён.")
            api("deleteWebhook")
            print("Webhook отключён. Секреты остаются в Cloudflare.")
        elif not me.get("can_join_groups", True):
            raise SystemExit("Разрешите группы в BotFather.")
        else:
            connect(api, base, token, me["username"])
    except APIError as exc:
        raise SystemExit(f"Ошибка Telegram {exc.code}. Проверьте токен и доступ к сети.") from None
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            f"Wrangler не загрузил секреты (код {exc.returncode}). Проверьте npx.cmd wrangler whoami."
        ) from None
    except FileNotFoundError:
        raise SystemExit("Не найден Node.js. Проверьте node --version.") from None
    except OSError:
        raise SystemExit("Не удалось запустить Wrangler. Проверьте установку Node.js и npm ci.") from None


if __name__ == "__main__":
    main()
