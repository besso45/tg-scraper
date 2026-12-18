#!/usr/bin/env python3
# language: Python 3.11+, file: tg_comments_no_account.py
# Сбор username'ов из комментариев канала cs3news через Telethon.
# Требует: pip install telethon

import asyncio
import json
import os
import sys
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import FloodWaitError

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
PHONE = os.environ["TG_PHONE"]
SESSION_B64 = os.environ.get("TG_SESSION_B64", "")

CHANNELS = ["cs3news"]
MAX_POSTS_PER_CHANNEL = 100
MAX_COMMENTS_PER_POST = 300
DELAY_BETWEEN_POSTS = 1.5


def load_session() -> str:
    """Восстановить файл сессии из base64-секрета, если он есть."""
    import base64
    if not SESSION_B64:
        return ""
    raw = base64.b64decode(SESSION_B64.encode())
    Path("scraper.session").write_bytes(raw)
    return "scraper"


async def main() -> None:
    session_name = load_session() or "scraper"
    client = TelegramClient(session_name, API_ID, API_HASH)

    await client.start(phone=PHONE)
    me = await client.get_me()
    print(f"[*] Вошли как: {me.username or me.id}")

    all_results = []
    seen = set()

    for channel in CHANNELS:
        entity = await client.get_entity(channel)
        full = await client.get_entity(entity)

        # Связанная группа обсуждений
        from telethon.tl.functions.channels import GetFullChannelRequest
        full_info = await client(GetFullChannelRequest(entity))
        linked_id = getattr(full_info.full_chat, "linked_chat_id", None)

        if not linked_id:
            print(f"[!] {channel}: обсуждение не привязано", file=sys.stderr)
            continue

        print(f"[*] {channel}: связанная группа {linked_id}")

        messages = await client.get_messages(entity, limit=MAX_POSTS_PER_CHANNEL)
        posts_with_comments = [m for m in messages if getattr(m, "replies", None) and m.replies.replies > 0]
        print(f"    постов с комментариями: {len(posts_with_comments)}")

        for i, post in enumerate(posts_with_comments, 1):
            try:
                async for comment in client.iter_messages(
                    linked_id,
                    reply_to=post.id,
                    limit=MAX_COMMENTS_PER_POST,
                ):
                    sender = await comment.get_sender()
                    if sender is None:
                        continue
                    username = getattr(sender, "username", None)
                    key = (username or f"id:{sender.id}").lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    all_results.append({
                        "channel": channel,
                        "post_id": post.id,
                        "user_id": sender.id,
                        "username": username,
                        "first_name": getattr(sender, "first_name", None),
                        "last_name": getattr(sender, "last_name", None),
                    })
            except FloodWaitError as exc:
                print(f"[~] FloodWait {exc.seconds}s", file=sys.stderr)
                await asyncio.sleep(exc.seconds + 5)

            if i % 10 == 0:
                print(f"    обработано {i}/{len(posts_with_comments)}, собрано {len(all_results)}")
            await asyncio.sleep(DELAY_BETWEEN_POSTS)

    # Сохранить обновлённую сессию обратно в base64 для следующего запуска
    import base64
    if Path("scraper.session").exists():
        b64 = base64.b64encode(Path("scraper.session").read_bytes()).decode()
        print(f"[*] SESSION_B64_UPDATE={b64[:80]}...")

    Path("usernames.json").write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")
    unique = sorted({r["username"] for r in all_results if r["username"]}, key=str.lower)
    Path("usernames.txt").write_text("\n".join(unique), encoding="utf-8")

    print(f"[+] Готово: записей {len(all_results)}, уникальных username {len(unique)}")


if __name__ == "__main__":
    asyncio.run(main())
