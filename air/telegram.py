"""Отправка сообщений в Telegram (Bot API, без сторонних библиотек)."""
import html
import json
import os
import urllib.parse
import urllib.request

from . import config

EMOJI = {"green": "🟢", "yellow": "🟡", "orange": "🟠", "red": "🔴", "maroon": "🟣", "unknown": "⚪️"}
MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def fmt(v, nd=0):
    if v is None:
        return "—"
    return (("%." + str(nd) + "f") % v).replace(".", ",")


def daily_message(r, dashboard_url, slot="morning", city=None):
    e = html.escape
    lvl = r["level"]
    now = r["now"]
    where = (city or config.CITIES[0])["in"]
    title = {"morning": "Утро %s", "day": "☀️ День %s", "evening": "🌙 Вечер %s"}[slot] % where
    lines = [
        "%s <b>%s</b> — %d %s, %s" % (EMOJI[lvl["key"]], title, now.day, MONTHS[now.month - 1],
                                      now.strftime("%H:%M")),
        "",
    ]
    if r["pm25"] is None:
        lines.append("Сейчас нет данных ни от одного источника.")
    else:
        lines += [
            "<b>PM2.5: %s мкг/м³</b> — %s" % (fmt(r["pm25"]), e(lvl["name"].lower())),
            "×%s нормы ВОЗ · ×%s ПДК РК (сут.)" % (fmt(r["times_who"], 1), fmt(r["times_pdk"], 1)),
            "AQI (шкала США) %s — %s" % (r["aqi"], r["aqi_name"]),
        ]
        if slot == "evening" and r.get("day_mean") is not None:
            dm = r["day_mean"]
            lines.append("<b>За день в среднем: %s мкг/м³</b> — ×%s ВОЗ · ×%s ПДК РК (%s)"
                         % (fmt(dm), fmt(dm / config.WHO_PM25_24H, 1), fmt(dm / config.KZ_PDK_PM25_SS, 1),
                            e(r["day_mean_basis"])))
        elif r.get("mean24") is not None:
            lines.append("Среднее за сутки: %s мкг/м³ (×%s ВОЗ)" % (fmt(r["mean24"]), fmt(r["mean24"] / config.WHO_PM25_24H, 1)))
    risk = r["smog"]
    if slot == "evening":
        icon = {"high": "⚠️", "moderate": "⚠️"}.get(risk["level"], "🌬")
        lines += ["", "%s Ночью и завтра: %s" % (icon, e(risk["text"]))]
        if r["pm25"] is not None:
            ok_to_air = lvl["key"] in ("green", "yellow") and risk["level"] == "low"
            lines.append("🪟 " + ("Можно коротко проветрить перед сном." if ok_to_air
                                 else "На ночь окна лучше закрыть, очиститель — включить."))
    elif risk["level"] in ("high", "moderate"):
        lines += ["", "⚠️ " + e(risk["text"])]
    fc_list = r["forecast"][1:4] if slot == "evening" else r["forecast"][:3]
    if fc_list:
        fc = []
        start = 1 if slot == "evening" else 0
        for k, d in enumerate(fc_list):
            i = k + start
            name = ["сегодня", "завтра"][i] if i < 2 else _wd(d["date"])
            fc.append("%s %s %s" % (name, EMOJI[d["level"]["key"]], fmt(d["mean"])))
        lines += ["", "Прогноз (модель, ср. за день): " + " · ".join(fc)]
        if (r.get("model_bias") or 0) >= 1.5:
            lines.append("<i>Модель сейчас занижает в ×%s раза относительно станций — реальные значения, "
                         "скорее всего, будут выше прогноза.</i>" % fmt(r["model_bias"], 1))
    lines += [""] + ["• " + e(a) for a in r["advice"]]
    src = []
    for d in r["discrepancies"]:
        short = d["name"].split(" (")[0].split(" /")[0]
        src.append("%s %s%s" % (e(short), fmt(d["pm25"]), " ⚡" if d["flag"] else ""))
    if src:
        lines += ["", "<i>Источники: " + " · ".join(src) + "</i>"]
        if any(d["flag"] for d in r["discrepancies"]):
            lines.append("<i>⚡ — сильное расхождение с главным значением</i>")
    if dashboard_url:
        lines += ["", '📊 <a href="%s">Дашборд</a>' % e(dashboard_url, quote=True)]
    return "\n".join(lines)


SLOT_TITLE = {"morning": "🌅 Воздух утром", "day": "☀️ Воздух днём", "evening": "🌙 Воздух вечером"}


def summary_message(parts, dashboard_url, slot="morning"):
    """Короткая сводка по всем городам в одном сообщении + ссылка на общий дашборд."""
    e = html.escape
    now = parts[0][1]["now"]
    lines = ["<b>%s</b> — %d %s, %s" % (SLOT_TITLE[slot], now.day, MONTHS[now.month - 1], now.strftime("%H:%M")), ""]
    warn = []
    worst = None
    for city, r, _ in parts:
        lvl = r["level"]
        if r["pm25"] is None:
            lines += ["⚪️ <b>%s</b>: нет данных" % e(city["name"]), ""]
            continue
        if worst is None or lvl["index"] > worst["index"]:
            worst = lvl
        lines.append("%s <b>%s: %s мкг/м³</b> — %s" % (EMOJI[lvl["key"]], e(city["name"]), fmt(r["pm25"]),
                                                     e(lvl["name"].lower())))
        extra = ["×%s ВОЗ · ×%s ПДК РК" % (fmt(r["times_who"], 1), fmt(r["times_pdk"], 1))]
        fc = r.get("forecast") or []
        if slot == "evening":
            if r.get("day_mean") is not None:
                extra.append("за день ~%s" % fmt(r["day_mean"]))
            if len(fc) > 1:
                extra.append("завтра %s %s" % (EMOJI[fc[1]["level"]["key"]], fmt(fc[1]["mean"])))
        elif fc:
            extra.append("за сегодня ~%s" % fmt(fc[0]["mean"]))
        lines += ["      " + " · ".join(extra), ""]
        if r["smog"]["level"] in ("high", "moderate"):
            st = r["smog"]["text"]
            warn.append("⚠️ %s: %s" % (e(city["name"]), e(st[:1].lower() + st[1:])))
    lines += warn + ([""] if warn else [])
    if worst is not None:
        advice = config.ADVICE.get(worst["key"], [])[:2]
        lines += ["• " + e(a) for a in advice]
        if slot == "evening":
            calm = all(r["smog"]["level"] == "low" for _, r, _ in parts)
            lines.append("🪟 " + ("Можно коротко проветрить перед сном." if worst["key"] in ("green", "yellow") and calm
                                 else "На ночь окна лучше закрыть, очиститель — включить."))
    if dashboard_url:
        lines += ["", '📊 <a href="%s">Дашборд — оба города</a>' % e(dashboard_url, quote=True)]
    return "\n".join(lines).replace("\n\n\n", "\n\n")


def alert_message(r, reason, dashboard_url, city=None):
    lvl = r["level"]
    lines = [
        "%s‼️ <b>Резко ухудшился воздух %s</b>" % (EMOJI[lvl["key"]], (city or config.CITIES[0])["in"]),
        "",
        "PM2.5: <b>%s мкг/м³</b> (%s), ×%s нормы ВОЗ" % (fmt(r["pm25"]), html.escape(reason), fmt(r["times_who"], 1)),
        "",
    ] + ["• " + html.escape(a) for a in r["advice"]]
    if dashboard_url:
        lines += ["", '📊 <a href="%s">Дашборд</a>' % html.escape(dashboard_url, quote=True)]
    return "\n".join(lines)


def _wd(date):
    from datetime import date as D
    y, m, d = map(int, date.split("-"))
    return WEEKDAYS[D(y, m, d).weekday()]


# Получатели: чаты из секрета TELEGRAM_CHAT_ID (можно несколько через запятую) и подписчики бота.
_EXTRA = []


def set_subscribers(chats):
    global _EXTRA
    _EXTRA = [str(c) for c in chats]


def recipients():
    out = []
    for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") + _EXTRA:
        c = c.strip()
        if c and c not in out:
            out.append(c)
    return out


def _token():
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()


def _api(method, params, timeout=None):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/%s" % (_token(), method), data=data)
    with urllib.request.urlopen(req, timeout=timeout or config.HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode())


def send(text, chats=None):
    """Текст во все чаты (или в указанные). True, если дошло хотя бы в один."""
    chats = recipients() if chats is None else chats
    if not _token() or not chats:
        print("Telegram: нет TELEGRAM_BOT_TOKEN / получателей — сообщение не отправлено.")
        return False
    sent = 0
    for chat in chats:
        try:  # не печатаем URL и номера чатов: в URL токен
            ok = _api("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                                      "disable_web_page_preview": "true"}).get("ok")
        except Exception as e:
            print("Telegram: ошибка отправки (%s %s)" % (type(e).__name__, getattr(e, "code", "")))
            ok = False
        sent += bool(ok)
    print("Telegram: текст отправлен в %d из %d чатов" % (sent, len(chats)))
    return sent > 0


CAPTION_LIMIT = 1024  # лимит подписи к фото в Telegram (видимые символы)


def _visible_len(text):
    import re
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)))


def _send_photo_one(chat, img, caption):
    boundary = "----astanaair%s" % os.urandom(8).hex()
    body = b""
    for k, v in (("chat_id", chat), ("parse_mode", "HTML"), ("caption", caption)):
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, k, v)).encode()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"dashboard.png\"\r\n"
             "Content-Type: image/png\r\n\r\n" % boundary).encode() + img + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendPhoto" % _token(), data=body,
                                 headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return bool(json.loads(resp.read().decode()).get("ok"))
    except Exception as e:  # не печатаем URL: в нём токен
        print("Telegram: ошибка отправки фото (%s %s)" % (type(e).__name__, getattr(e, "code", "")))
        return False


def send_report(text, photo_path=None, short_caption="Дашборд — качество воздуха", chats=None):
    """Сводка в каждый чат: картинка с текстом в подписи. Если текст длиннее лимита подписи —
    картинка с короткой подписью и текст следом. Если с картинкой не вышло — просто текст."""
    chats = recipients() if chats is None else chats
    if not _token() or not chats:
        print("Telegram: нет TELEGRAM_BOT_TOKEN / получателей — сообщение не отправлено.")
        return False
    img = None
    if photo_path:
        with open(photo_path, "rb") as f:
            img = f.read()
    long_text = _visible_len(text) > CAPTION_LIMIT
    sent = 0
    for chat in chats:
        if img and _send_photo_one(chat, img, short_caption if long_text else text):
            sent += 1 if not long_text else send(text, [chat])
        else:
            sent += send(text, [chat])
    print("Telegram: сводка доставлена в %d из %d чатов" % (sent, len(chats)))
    return sent > 0


def sync_subscribers(state):
    """Подписка без ручного сбора номеров: читаем новые события бота (getUpdates).
    /start в личке или добавление бота в группу — подписка; /stop или удаление из группы — отписка.
    Возвращает чаты, подписавшиеся с прошлого запуска (им сразу шлём текущую сводку)."""
    subs = state.setdefault("subscribers", [])
    if not _token():
        return []
    try:
        res = _api("getUpdates", {"offset": state.get("tg_offset", 0), "timeout": 0,
                                  "allowed_updates": json.dumps(["message", "my_chat_member"])})
    except Exception as e:
        print("Telegram: не удалось прочитать подписки (%s)" % type(e).__name__)
        return []
    new = []
    for u in res.get("result", []):
        state["tg_offset"] = u["update_id"] + 1
        chat, action = None, None
        if "my_chat_member" in u:
            m = u["my_chat_member"]
            chat = m["chat"]["id"]
            action = "stop" if m["new_chat_member"]["status"] in ("left", "kicked") else "start"
        elif "message" in u:
            m = u["message"]
            chat = m["chat"]["id"]
            cmd = (m.get("text") or "").split("@")[0].split(" ")[0].lower()
            action = {"/start": "start", "/stop": "stop"}.get(cmd)
        if chat is None or action is None:
            continue
        chat = str(chat)
        if action == "start" and chat not in subs:
            subs.append(chat)
            new.append(chat)
            send("✅ Подписка оформлена: сводки о воздухе в Астане и Усть-Каменогорске "
                 "около 7:30, 13:00 и 19:00, плюс предупреждения о резком ухудшении. "
                 "Отписаться — /stop.", [chat])
        elif action == "stop" and chat in subs:
            subs.remove(chat)
            if chat in new:
                new.remove(chat)
            send("Вы отписаны от сводок. Вернуться — /start.", [chat])
    print("Telegram: подписчиков %d, новых %d" % (len(subs), len(new)))
    return new


