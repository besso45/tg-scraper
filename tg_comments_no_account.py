#!/usr/bin/env python3
# language: Python 3.11+, file: tg_comments_no_account.py
# Сбор username'ов из комментариев публичных каналов Telegram.
# Без аккаунта, api_id, api_hash. Только стандартная библиотека Python.
# Требует: ничего. Запуск: python tg_comments_no_account.py

import json
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ── НАСТРОЙКИ ──────────────────────────────────────────────────────────────
CHANNELS = [
    "durov",
    "telegram",
]

MAX_POSTS_PER_CHANNEL = 50      # сколько последних постов канала смотреть
MAX_COMMENTS_PER_POST = 200     # потолок комментариев на один пост
DELAY_BETWEEN_POSTS = 1.0       # пауза между постами, сек
DELAY_BETWEEN_CHANNELS = 3.0    # пауза между каналами, сек
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
# ───────────────────────────────────────────────────────────────────────────

BASE = "https://t.me"


class CommentParser(HTMLParser):
    """Достаёт авторов и текст комментариев из HTML-фрагмента виджета t.me."""

    def __init__(self):
        super().__init__()
        self.comments = []
        self._div_depth = 0
        self._msg_div_depth = None
        self._in_author = False
        self._in_text = False
        self._current = None

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        cls = attr.get("class", "")

        if tag == "div":
            self._div_depth += 1
            if "tgme_widget_message" in cls and attr.get("data-post-id"):
                self._msg_div_depth = self._div_depth
                self._current = {
                    "post_id": attr["data-post-id"],
                    "username": None,
                    "display_name": "",
                    "text": "",
                }

        if self._current is not None:
            if tag == "a" and "tgme_widget_message_owner_name" in cls:
                self._in_author = True
                href = attr.get("href", "").rstrip("/")
                name = href.split("/")[-1] if href else ""
                if name and not name.startswith("c"):
                    self._current["username"] = name
            elif tag == "div" and "tgme_widget_message_text" in cls:
                self._in_text = True

    def handle_endtag(self, tag):
        if self._current is not None:
            if tag == "a" and self._in_author:
                self._in_author = False
            elif tag == "div" and self._in_text:
                self._in_text = False

        if tag == "div":
            if self._current is not None and self._div_depth == self._msg_div_depth:
                if self._current.get("username"):
                    self.comments.append(self._current)
                self._current = None
                self._msg_div_depth = None
            self._div_depth = max(0, self._div_depth - 1)

    def handle_data(self, data):
        if self._current is None:
            return
        if self._in_author:
            self._current["display_name"] += data
        elif self._in_text:
            self._current["text"] += data


def parse_comments_html(chunk: str) -> list[dict]:
    parser = CommentParser()
    parser.feed(chunk)
    return parser.comments


def fetch(url: str, data: dict | None = None, timeout: int = 30) -> str:
    headers = {"User-Agent": USER_AGENT}
    body = None
    if data is not None:
        body = urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = Request(url, data=body, headers=headers)
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def get_channel_posts(channel: str, limit: int) -> list[int]:
    post_ids: list[int] = []
    before = None

    while len(post_ids) < limit:
        url = f"{BASE}/s/{channel}"
        if before:
            url += "?" + urlencode({"before": before})
        try:
            page = fetch(url)
        except (HTTPError, URLError, TimeoutError) as exc:
            print(f"[!] Канал {channel}: {exc}", file=sys.stderr)
            break

        ids = [int(x) for x in re.findall(r'data-post-id="[^/]+/(\d+)"', page)]
        if not ids:
            break
        post_ids.extend(ids)

        m = re.search(r'data-before="(\d+)"', page)
        if not m or m.group(1) == before:
            break
        before = m.group(1)
        time.sleep(0.5)

    return post_ids[:limit]


def fetch_post_comments(channel: str, post_id: int, limit: int) -> list[dict]:
    url = f"{BASE}/{channel}/{post_id}?embed=1&discussion=1"
    try:
        page = fetch(url)
    except (HTTPError, URLError, TimeoutError) as exc:
        print(f"  [!] Пост {post_id}: {exc}", file=sys.stderr)
        return []

    if 'name="discussion_hash"' not in page:
        return []

    form: dict[str, str] = {}
    for name, value in re.findall(
        r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page
    ):
        form[name] = value
    for value, name in re.findall(
        r'<input[^>]*type="hidden"[^>]*value="([^"]*)"[^>]*name="([^"]+)"', page
    ):
        form.setdefault(name, value)

    m_api = re.search(r"TWidgetAuth\.init\((\{.*?\})\)", page)
    api_url = None
    if m_api:
        try:
            api_url = json.loads(m_api.group(1)).get("api_url")
        except json.JSONDecodeError:
            api_url = None

    all_comments = parse_comments_html(page)

    m_before = re.search(r'data-before="(\d+)"', page)
    before_id = m_before.group(1) if m_before else None

    while api_url and before_id and len(all_comments) < limit:
        try:
            chunk = fetch(api_url, data={**form, "method": "loadComments", "before_id": before_id})
        except (HTTPError, URLError, TimeoutError) as exc:
            print(f"  [!] Пост {post_id} loadComments: {exc}", file=sys.stderr)
            break

        batch = parse_comments_html(chunk)
        if not batch:
            break
        all_comments.extend(batch)

        m_next = re.search(r'data-before="(\d+)"', chunk)
        if not m_next or m_next.group(1) == before_id:
            break
        before_id = m_next.group(1)
        time.sleep(0.5)

    seen: set[str] = set()
    unique: list[dict] = []
    for c in all_comments:
        u = (c.get("username") or "").lower()
        if not u or u in seen:
            continue
        seen.add(u)
        unique.append(c)
        if len(unique) >= limit:
            break
    return unique


def main() -> None:
    if not CHANNELS:
        print("Заполни CHANNELS", file=sys.stderr)
        return

    all_results: list[dict] = []
    seen_usernames: set[str] = set()

    for raw_channel in CHANNELS:
        channel = raw_channel.strip().rstrip("/")
        channel = channel.replace("https://t.me/", "").replace("t.me/", "").lstrip("@")
        print(f"[*] Канал: {channel}")

        post_ids = get_channel_posts(channel, MAX_POSTS_PER_CHANNEL)
        print(f"    найдено постов: {len(post_ids)}")

        for i, post_id in enumerate(post_ids, 1):
            comments = fetch_post_comments(channel, post_id, MAX_COMMENTS_PER_POST)
            for c in comments:
                u = c["username"].lower()
                if u not in seen_usernames:
                    seen_usernames.add(u)
                    c["channel"] = channel
                    all_results.append(c)
            if i % 10 == 0:
                print(f"    обработано постов: {i}/{len(post_ids)}")
            time.sleep(DELAY_BETWEEN_POSTS)

        time.sleep(DELAY_BETWEEN_CHANNELS)

    out_json = Path("usernames.json")
    out_json.write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")

    unique_names = sorted({r["username"] for r in all_results if r.get("username")}, key=str.lower)
    out_txt = Path("usernames.txt")
    out_txt.write_text("\n".join(unique_names), encoding="utf-8")

    print(f"[+] Готово: записей {len(all_results)}, уникальных username {len(unique_names)}")


if __name__ == "__main__":
    main()
