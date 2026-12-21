"""Сборщики данных из бесплатных открытых источников.

Каждый сборщик возвращает словарь одного формата. Ошибка одного источника
не ломает остальные: run_all() ловит исключения и пишет их в поле error.
"""
import json
import math
import os
import re
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from . import config
from .analysis import aqi_to_pm25_legacy

ASTANA_TZ = timezone(timedelta(hours=config.UTC_OFFSET_H))


def now_local():
    return datetime.now(ASTANA_TZ)


def http_get(url, headers=None, timeout=config.HTTP_TIMEOUT):
    h = {"User-Agent": config.USER_AGENT}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def http_json(url, **kw):
    return json.loads(http_get(url, **kw))


def distance_km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def _empty(sid, name, kind, url):
    return {"id": sid, "name": name, "kind": kind, "url": url, "ok": False,
            "error": None, "updated": None, "pm25": None, "pollutants": {},
            "stations": [], "note": None}


# ---------------------------------------------------------------- Open-Meteo
def open_meteo(city):
    """Модель CAMS (Copernicus): текущие значения, 7 дней истории, 5 дней прогноза + погода."""
    src = _empty("open_meteo", "Open-Meteo (модель CAMS)", "model",
                 "https://open-meteo.com/en/docs/air-quality-api")
    q = urllib.parse.urlencode({
        "latitude": city["lat"], "longitude": city["lon"], "timezone": config.TZ,
        "current": "pm2_5,pm10,nitrogen_dioxide,sulphur_dioxide,carbon_monoxide,ozone,us_aqi",
        "hourly": "pm2_5,pm10,nitrogen_dioxide,us_aqi",
        "past_days": 7, "forecast_days": 5,
    })
    d = http_json("https://air-quality-api.open-meteo.com/v1/air-quality?" + q)
    c = d["current"]
    src.update(ok=True, updated=c["time"], pm25=c.get("pm2_5"))
    src["pollutants"] = {
        "pm25": c.get("pm2_5"), "pm10": c.get("pm10"), "no2": c.get("nitrogen_dioxide"),
        "so2": c.get("sulphur_dioxide"), "co": c.get("carbon_monoxide"), "o3": c.get("ozone"),
    }
    src["us_aqi"] = c.get("us_aqi")
    h = d["hourly"]
    src["hourly"] = [
        {"time": t, "pm25": h["pm2_5"][i], "pm10": h["pm10"][i], "no2": h["nitrogen_dioxide"][i]}
        for i, t in enumerate(h["time"]) if h["pm2_5"][i] is not None
    ]
    src["note"] = "Модельная оценка, а не замер. Зимой обычно занижает городской смог."

    # Погода для оценки риска инверсии
    wq = urllib.parse.urlencode({
        "latitude": city["lat"], "longitude": city["lon"], "timezone": config.TZ,
        "current": "temperature_2m,wind_speed_10m,relative_humidity_2m",
        "hourly": "temperature_2m,wind_speed_10m,boundary_layer_height",
        "wind_speed_unit": "ms", "forecast_days": 3,
    })
    try:
        w = http_json("https://api.open-meteo.com/v1/forecast?" + wq)
        wh = w["hourly"]
        src["weather"] = {
            "current": w.get("current", {}),
            "hourly": [
                {"time": t, "temp": wh["temperature_2m"][i], "wind": wh["wind_speed_10m"][i],
                 "blh": (wh.get("boundary_layer_height") or [None] * len(wh["time"]))[i]}
                for i, t in enumerate(wh["time"])
            ],
        }
    except Exception as e:  # погода не критична
        src["weather"] = None
        src["weather_error"] = str(e)
    return src


# ---------------------------------------------------------------------- WAQI
def waqi(city):
    """Наземные станции из сети WAQI/aqicn.org (нужен бесплатный токен WAQI_TOKEN)."""
    src = _empty("waqi", "WAQI / aqicn.org (станции)", "stations", "https://aqicn.org/city/%s/" % city["waqi"])
    token = os.environ.get("WAQI_TOKEN", "").strip()
    if not token:
        src["error"] = "нет токена WAQI_TOKEN (бесплатно: aqicn.org/data-platform/token)"
        return src
    s, w, n, e = city["bbox"]
    b = http_json("https://api.waqi.info/v2/map/bounds?" + urllib.parse.urlencode(
        {"latlng": "%s,%s,%s,%s" % (s, w, n, e), "networks": "all", "token": token}))
    if b.get("status") != "ok":
        raise RuntimeError("WAQI: %s" % b.get("data"))
    fresh_limit = now_local() - timedelta(hours=6)
    stations = []
    for st in b["data"][:25]:
        try:
            f = http_json("https://api.waqi.info/feed/@%s/?token=%s" % (st["uid"], token))
            if f.get("status") != "ok":
                continue
            fd = f["data"]
            iaqi = fd.get("iaqi", {})
            t_iso = fd.get("time", {}).get("iso")
            t = datetime.fromisoformat(t_iso) if t_iso else None
            pm25_aqi = (iaqi.get("pm25") or {}).get("v")
            stations.append({
                "name": fd.get("city", {}).get("name") or st.get("station", {}).get("name"),
                "lat": st["lat"], "lon": st["lon"],
                "aqi": pm25_aqi,
                # WAQI отдаёт не мкг/м³, а суб-индекс AQI: переводим обратно (приблизительно)
                "pm25": aqi_to_pm25_legacy(pm25_aqi) if pm25_aqi is not None else None,
                "pm10_aqi": (iaqi.get("pm10") or {}).get("v"),
                "updated": t.astimezone(ASTANA_TZ).strftime("%Y-%m-%d %H:%M") if t else None,
                "fresh": bool(t and t >= fresh_limit),
                "url": fd.get("city", {}).get("url"),
                "forecast": fd.get("forecast", {}).get("daily", {}).get("pm25", []),
            })
        except Exception:
            continue
    src["stations"] = stations
    fresh = [x["pm25"] for x in stations if x["fresh"] and x["pm25"] is not None]
    if not fresh:
        src["error"] = "нет свежих данных станций WAQI рядом (%s)" % city["name"]
        return src
    src.update(ok=True, pm25=round(statistics.median(fresh), 1),
               updated=max(x["updated"] for x in stations if x["fresh"]))
    src["pollutants"] = {"pm25": src["pm25"]}
    src["note"] = ("Медиана %d станций. WAQI публикует AQI, концентрация пересчитана обратно "
                   "по шкале US EPA — это приближение." % len(fresh))
    return src


# --------------------------------------------------------- Sensor.Community
def sensor_community(city):
    """Народные датчики Sensor.Community (luftdaten), без ключа."""
    src = _empty("sensor_community", "Sensor.Community (народные датчики)", "sensor",
                 "https://maps.sensor.community/#11/%s/%s" % (city["lat"], city["lon"]))
    d = http_json("https://data.sensor.community/airrohr/v1/filter/area=%s,%s,25"
                  % (city["lat"], city["lon"]), timeout=60)
    by_loc = {}
    for x in d:
        vals = {v["value_type"]: v["value"] for v in x.get("sensordatavalues", [])}
        if "P2" not in vals:
            continue
        loc = x["location"]
        key = loc.get("id")
        try:
            pm25, pm10 = float(vals["P2"]), float(vals.get("P1", "nan"))
        except ValueError:
            continue
        by_loc[key] = {
            "name": "Датчик #%s" % x["sensor"]["id"] + (" (в помещении)" if loc.get("indoor") else ""),
            "lat": float(loc["latitude"]), "lon": float(loc["longitude"]),
            "pm25": round(pm25, 1), "pm10": None if math.isnan(pm10) else round(pm10, 1),
            "updated": _utc_to_local(x["timestamp"]), "fresh": True,
            "indoor": bool(loc.get("indoor")),
        }
    outdoor = [s for s in by_loc.values() if not s["indoor"]]
    src["stations"] = list(by_loc.values())
    if not outdoor:
        src["error"] = "нет активных уличных датчиков"
        return src
    src.update(ok=True, pm25=round(statistics.median(s["pm25"] for s in outdoor), 1),
               updated=max(s["updated"] for s in outdoor))
    src["pollutants"] = {"pm25": src["pm25"]}
    src["note"] = ("%d датчик(ов). Дешёвые датчики завышают значения при высокой влажности "
                   "и тумане." % len(outdoor))
    return src


def _utc_to_local(ts):
    t = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return t.astimezone(ASTANA_TZ).strftime("%Y-%m-%d %H:%M")


# -------------------------------------------------------------------- AirKaz
def airkaz(city):
    """Датчики AirKaz.org: данные встроены в страницу как JSON (var sensors_data)."""
    src = _empty("airkaz", "AirKaz.org (датчики по районам)", "sensor", "https://airkaz.org/%s.php" % city["airkaz"])
    page = http_get(src["url"], headers={"User-Agent": "Mozilla/5.0"})
    i = page.find("var sensors_data = ")
    if i < 0:
        raise RuntimeError("структура страницы AirKaz изменилась")
    i += len("var sensors_data = ")
    j = page.find("</script>", i)
    data = json.loads(page[i:j].strip().rstrip(";"))
    limit = now_local().replace(tzinfo=None) - timedelta(hours=3)
    stations, total, seen = [], 0, set()
    for x in data:
        # Для живых датчиков AirKaz отдаёт 24 записи: hour="now" — текущее значение,
        # hour="0".."23" — почасовая история. Берём только текущее, по одному на датчик.
        if str(x.get("hour")) != "now" or x.get("id") in seen:
            continue
        seen.add(x.get("id"))
        try:
            lat, lon = float(x["lat"]), float(x["lng"])
        except (TypeError, ValueError):
            continue
        if distance_km(lat, lon, city["lat"], city["lon"]) > 30:
            continue
        total += 1
        if x.get("pm25") in (None, ""):
            continue
        t = datetime.strptime(x["date"], "%Y-%m-%d %H:%M:%S") if x.get("date") else None
        stations.append({
            "name": x.get("name"), "lat": lat, "lon": lon,
            "pm25": round(float(x["pm25"]), 1),
            "pm10": round(float(x["pm10"]), 1) if x.get("pm10") not in (None, "") else None,
            "pm25_24h": round(float(x["pm25ss"]), 1) if x.get("pm25ss") not in (None, "") else None,
            "updated": t.strftime("%Y-%m-%d %H:%M") if t else None,
            "fresh": bool(t and t >= limit),
        })
    src["stations"] = stations
    fresh = [s["pm25"] for s in stations if s["fresh"]]
    if not fresh:
        src["error"] = "%s %d датчиков AirKaz, но ни один не присылает свежих данных" % (city["in"][0].upper() + city["in"][1:], total)
        return src
    src.update(ok=True, pm25=round(statistics.median(fresh), 1),
               updated=max(s["updated"] for s in stations if s["fresh"]))
    src["pollutants"] = {"pm25": src["pm25"]}
    src["note"] = "%d из %d датчиков с данными за последние 3 часа." % (len(fresh), total)
    return src


# ---------------------------------------------------------------- Казгидромет
def kazhydromet(city=None):
    """Ежедневный бюллетень Казгидромета (НМУ). Публикуется только RAR-архивом,
    поэтому берём ссылку и дату свежего выпуска, а не текст предупреждения."""
    src = _empty("kazhydromet", "Казгидромет: бюллетень НМУ", "official",
                 "https://www.kazhydromet.kz/ru/ecology/ezhednevnyy-byulleten-sostoyaniya-vozdushnogo-basseyna-nmu")
    page = http_get(src["url"], headers={"User-Agent": "Mozilla/5.0"})
    files = re.findall(r'/uploads/files_calendar/(\d+)/file/([^"\']+?(\d{2})-(\d{2})-(\d{4})-rus\.\w+)', page)
    if not files:
        raise RuntimeError("не найдено ни одного бюллетеня на странице")
    fid, fname, dd, mm, yyyy = max(files, key=lambda f: int(f[0]))
    src.update(ok=True, updated="%s-%s-%s" % (yyyy, mm, dd))
    src["bulletin_url"] = "https://www.kazhydromet.kz/uploads/files_calendar/%s/file/%s" % (fid, fname)
    src["bulletin_date"] = "%s.%s.%s" % (dd, mm, yyyy)
    src["note"] = "Официальный бюллетень с прогнозом НМУ (архив RAR, текст не разбирается автоматически)."
    return src


ALL = [
    (open_meteo, "Open-Meteo (модель CAMS)", "model"),
    (waqi, "WAQI / aqicn.org (станции)", "stations"),
    (sensor_community, "Sensor.Community (народные датчики)", "sensor"),
    (airkaz, "AirKaz.org (датчики по районам)", "sensor"),
    (kazhydromet, "Казгидромет: бюллетень НМУ", "official"),
]


SOURCE_DEADLINE_S = 90   # жёсткий предел на один источник: таймаут сокета не спасает от медленной «струйки»


def run_all(city=None, deadline=SOURCE_DEADLINE_S):
    """Все источники параллельно, каждый в фоновом (daemon) потоке с общим пределом времени.
    Зависший источник помечается недоступным и не задерживает ни остальных, ни выход программы."""
    import threading
    import time

    city = city or config.CITIES[0]
    results = {}

    def worker(fn):
        try:
            results[fn.__name__] = ("ok", fn(city))
        except Exception as e:
            results[fn.__name__] = ("err", str(e) if isinstance(e, RuntimeError)
                                    else "%s: %s" % (type(e).__name__, e))

    threads = []
    for fn, _, _ in ALL:
        t = threading.Thread(target=worker, args=(fn,), daemon=True)
        t.start()
        threads.append(t)
    end = time.monotonic() + deadline
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))

    out = []
    for fn, name, kind in ALL:
        status, val = results.get(fn.__name__, ("err", "не ответил за %d с" % deadline))
        if status == "ok":
            out.append(val)
        else:
            s = _empty(fn.__name__, name, kind, "")
            s["error"] = val
            out.append(s)
    return out
