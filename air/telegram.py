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


def send(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram: нет TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID — сообщение не отправлено.")
        return False
    data = urllib.parse.urlencode({
        "chat_id": chat, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token, data=data)
    try:
        with urllib.request.urlopen(req, timeout=config.HTTP_TIMEOUT) as resp:
            ok = json.loads(resp.read().decode()).get("ok")
    except Exception as e:  # не печатаем URL: в нём токен
        print("Telegram: ошибка отправки (%s %s)" % (type(e).__name__, getattr(e, "code", "")))
        return False
    print("Telegram: отправлено" if ok else "Telegram: API вернул ошибку")
    return bool(ok)


CAPTION_LIMIT = 1024  # лимит подписи к фото в Telegram (видимые символы)


def _visible_len(text):
    import re
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)))


def send_photo(path, caption, short_caption="Дашборд — качество воздуха"):
    """Фото со сводкой в подписи. Если текст длиннее лимита подписи —
    фото с короткой подписью, затем текст отдельным сообщением."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram: нет TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID — сообщение не отправлено.")
        return False
    long_text = _visible_len(caption) > CAPTION_LIMIT
    fields = {"chat_id": chat, "parse_mode": "HTML",
              "caption": short_caption if long_text else caption}
    boundary = "----astanaair%s" % os.urandom(8).hex()
    body = b""
    for k, v in fields.items():
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, k, v)).encode()
    with open(path, "rb") as f:
        img = f.read()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"dashboard.png\"\r\n"
             "Content-Type: image/png\r\n\r\n" % boundary).encode() + img + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode()
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendPhoto" % token, data=body,
                                 headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            ok = json.loads(resp.read().decode()).get("ok")
    except Exception as e:  # не печатаем URL: в нём токен
        print("Telegram: ошибка отправки фото (%s %s)" % (type(e).__name__, getattr(e, "code", "")))
        return False
    print("Telegram: фото отправлено" if ok else "Telegram: API вернул ошибку на фото")
    if ok and long_text:
        return send(caption)
    return bool(ok)


def send_report(text, photo_path=None, short_caption="Дашборд — качество воздуха"):
    """Сводка: со скриншотом, если он есть; при любой проблеме с фото — просто текст."""
    if photo_path and send_photo(photo_path, text, short_caption):
        return True
    return send(text)
