"""Расчёты: уровень светофора, AQI, превышение норм, сверка источников, риск смога."""
import statistics
from collections import OrderedDict
from datetime import datetime, timedelta

from . import config

# US EPA, редакция 2024 г.: (C_lo, C_hi, I_lo, I_hi) для PM2.5, мкг/м³
EPA_PM25_2024 = [
    (0.0, 9.0, 0, 50), (9.1, 35.4, 51, 100), (35.5, 55.4, 101, 150),
    (55.5, 125.4, 151, 200), (125.5, 225.4, 201, 300), (225.5, 325.4, 301, 500),
]
# Старая шкала (до 2024), её до сих пор использует WAQI для своих суб-индексов
EPA_PM25_LEGACY = [
    (0.0, 12.0, 0, 50), (12.1, 35.4, 51, 100), (35.5, 55.4, 101, 150),
    (55.5, 150.4, 151, 200), (150.5, 250.4, 201, 300), (250.5, 350.4, 301, 400),
    (350.5, 500.4, 401, 500),
]

AQI_NAMES = [(50, "хороший"), (100, "умеренный"), (150, "вредно для чувствительных групп"),
             (200, "вредный"), (300, "очень вредный"), (10 ** 9, "опасный")]


def pm25_to_aqi(c):
    if c is None:
        return None
    c = round(c, 1)
    for lo, hi, ilo, ihi in EPA_PM25_2024:
        if c <= hi:
            return round((ihi - ilo) / (hi - lo) * (max(c, lo) - lo) + ilo)
    return 500


def aqi_to_pm25_legacy(aqi):
    """Обратный пересчёт суб-индекса WAQI в мкг/м³ (приближённо)."""
    try:
        a = float(aqi)
    except (TypeError, ValueError):
        return None
    for lo, hi, ilo, ihi in EPA_PM25_LEGACY:
        if a <= ihi:
            return round((a - ilo) * (hi - lo) / (ihi - ilo) + lo, 1)
    return 500.0


def aqi_name(aqi):
    for top, name in AQI_NAMES:
        if aqi is not None and aqi <= top:
            return name
    return "—"


def level_for(pm25):
    if pm25 is None:
        return {"key": "unknown", "name": "Нет данных", "bg": "#8a8f98", "fg": "#ffffff", "index": -1}
    for i, (key, top, name, bg, fg) in enumerate(config.LEVELS):
        if pm25 <= top:
            return {"key": key, "name": name, "bg": bg, "fg": fg, "index": i}


def times(value, norm):
    return None if value is None else round(value / norm, 1)


# ----------------------------------------------------------- сверка источников
MEASURED = ("waqi", "airkaz", "sensor_community")


def choose_main(sources):
    """Главное значение PM2.5.

    1) Станции WAQI (официальные и референсные приборы), если есть свежие.
    2) AirKaz, если свежие ненулевые данные дают хотя бы 5 датчиков. При 2–3 датчиках
       медиана случайна: датчик в предгорьях выше слоя смога показывает ~1, а городской — 150.
    3) Модель Open-Meteo (CAMS).
    Одиночные народные датчики главными не бывают: один прибор на балконе
    легко ошибается в разы, поэтому он идёт только в сверку.
    """
    by = {s["id"]: s for s in sources}
    w = by.get("waqi")
    if w and w["ok"] and w["pm25"] is not None:
        return w["pm25"], "станции WAQI (медиана)", ["waqi"]
    a = by.get("airkaz")
    if a and a["ok"] and a["pm25"] is not None and sum(1 for x in a["stations"] if x["fresh"] and (x["pm25"] or 0) > 0.5) >= 5:
        return a["pm25"], "датчики AirKaz (медиана)", ["airkaz"]
    m = by.get("open_meteo")
    if m and m["ok"] and m["pm25"] is not None:
        return m["pm25"], "модель Open-Meteo/CAMS (замеров станций нет)", ["open_meteo"]
    return None, "нет данных", []


def discrepancies(sources, main):
    out = []
    if main is None:
        return out
    for s in sources:
        if not s["ok"] or s["pm25"] is None:
            continue
        diff = s["pm25"] - main
        ratio = s["pm25"] / main if main else None
        flag = abs(diff) >= 10 and (ratio is None or ratio >= 1.5 or ratio <= 1 / 1.5)
        out.append({"id": s["id"], "name": s["name"], "pm25": s["pm25"],
                    "diff": round(diff, 1), "ratio": round(ratio, 2) if ratio else None,
                    "flag": flag})
    return out


# ------------------------------------------------------------------- прогноз
def daily_forecast(om_source, today):
    """Суточные средние и максимумы PM2.5 по модели на сегодня и 4 дня вперёд."""
    if not om_source or not om_source.get("hourly"):
        return []
    days = OrderedDict()
    for h in om_source["hourly"]:
        d = h["time"][:10]
        if d >= today:
            days.setdefault(d, []).append(h["pm25"])
    out = []
    for d, vals in list(days.items())[:5]:
        mean = round(sum(vals) / len(vals), 1)
        out.append({"date": d, "mean": mean, "max": round(max(vals), 1),
                    "level": level_for(mean), "times_who": times(mean, config.WHO_PM25_24H)})
    return out


def smog_risk(om_source, now):
    """Риск зимнего смога (инверсии) на ближайшие 24 часа по прогнозу погоды.

    Смог в Астане копится, когда нет ветра, а слой перемешивания низкий
    (холодный воздух «накрывает» город крышкой) — дым ТЭЦ и печей не рассеивается.
    """
    w = (om_source or {}).get("weather")
    if not w:
        return {"level": "unknown", "text": "Нет прогноза погоды для оценки инверсии."}
    start = now.strftime("%Y-%m-%dT%H:00")
    nxt = [h for h in w["hourly"] if h["time"] >= start][:24]
    if not nxt:
        return {"level": "unknown", "text": "Нет прогноза погоды для оценки инверсии."}
    calm = [h for h in nxt if h["wind"] is not None and h["wind"] < 2.0]
    stagnant = [h for h in calm if h["blh"] is not None and h["blh"] < 150]
    tmin = min(h["temp"] for h in nxt if h["temp"] is not None)
    wmin = min(h["wind"] for h in nxt if h["wind"] is not None)
    frost = tmin <= -15
    if len(stagnant) >= 6 and frost:
        level, text = "high", "Высокий риск смога: штиль, сильный мороз и низкая «крышка» воздуха (инверсия) — дым ТЭЦ и печей будет копиться."
    elif len(stagnant) >= 6 or (len(calm) >= 8 and frost):
        level, text = "moderate", "Возможен смог: слабый ветер и застой воздуха в ближайшие сутки."
    else:
        level, text = "low", "Ветер будет разгонять дым — риск накопления смога низкий."
    return {"level": level, "text": text, "calm_hours": len(calm), "stagnant_hours": len(stagnant),
            "tmin": round(tmin), "wind_min": round(wmin, 1)}


# ------------------------------------------------------------- 24-часовое среднее
def mean_24h(history, now, current):
    """Среднее главного значения за 24 ч по истории запусков (если точек мало — None)."""
    since = (now - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")
    vals = [r["pm25"] for r in history if r.get("pm25") is not None and r["time"] >= since]
    if current is not None:
        vals.append(current)
    if len(vals) < 4:
        return None
    return round(sum(vals) / len(vals), 1)


def day_mean(history, om_source, now, current):
    """Среднее PM2.5 с полуночи до сейчас: по замерам запусков, если их хотя бы 3, иначе по модели."""
    today = now.strftime("%Y-%m-%d")
    vals = [r["pm25"] for r in history if r.get("pm25") is not None and r["time"].startswith(today)]
    if current is not None:
        vals.append(current)
    if len(vals) >= 3:
        return round(sum(vals) / len(vals), 1), "по замерам за день"
    end = now.strftime("%Y-%m-%dT%H:00")
    mv = [h["pm25"] for h in (om_source or {}).get("hourly") or []
          if h["time"].startswith(today) and h["time"] <= end]
    if mv:
        return round(sum(mv) / len(mv), 1), "по модели"
    return None, None


def model_mean_24h(om_source, now):
    if not om_source or not om_source.get("hourly"):
        return None
    end = now.strftime("%Y-%m-%dT%H:00")
    start = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:00")
    vals = [h["pm25"] for h in om_source["hourly"] if start < h["time"] <= end]
    return round(sum(vals) / len(vals), 1) if vals else None


# ----------------------------------------------------------------- алерт роста
def spike_alert(main, state, now):
    """Нужно ли отдельное уведомление о резком росте? Возвращает причину или None."""
    if main is None or main < config.SPIKE_MIN_PM25:
        return None
    last_val = state.get("last_sent_pm25")
    last_alert = state.get("last_alert_time")
    if last_alert:
        t = datetime.fromisoformat(last_alert)
        if now - t < timedelta(hours=config.ALERT_COOLDOWN_H):
            return None
    lvl = level_for(main)
    hour = now.hour
    q0, q1 = config.QUIET_HOURS
    if (hour >= q0 or hour < q1) and lvl["key"] != "maroon":
        return None
    if last_val is None:
        return "уровень «%s»" % lvl["name"]
    prev_lvl = level_for(last_val)
    if lvl["index"] > prev_lvl["index"] and main >= last_val * config.SPIKE_RATIO:
        return "рост с %.0f до %.0f мкг/м³" % (last_val, main)
    if lvl["index"] >= 3 and prev_lvl["index"] < 3:
        return "переход в «%s»" % lvl["name"]
    return None
