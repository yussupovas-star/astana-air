#!/usr/bin/env python3
"""Узнать chat_id: напишите боту /start, затем
   TELEGRAM_BOT_TOKEN=123:ABC python tools/telegram_chat_id.py
Токен берётся из переменной окружения, чтобы не попадал в историю shell-команд целиком."""
import json
import os
import sys
import urllib.request

token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
if not token:
    sys.exit("Задайте TELEGRAM_BOT_TOKEN")
with urllib.request.urlopen("https://api.telegram.org/bot%s/getUpdates" % token, timeout=20) as r:
    data = json.loads(r.read().decode())
seen = {}
for u in data.get("result", []):
    msg = u.get("message") or u.get("channel_post") or u.get("my_chat_member") or {}
    chat = msg.get("chat")
    if chat:
        seen[chat["id"]] = chat.get("title") or chat.get("username") or chat.get("first_name")
if not seen:
    print("Пусто: напишите боту любое сообщение (например /start) и запустите снова.")
for cid, name in seen.items():
    print("chat_id = %s  (%s)" % (cid, name))
