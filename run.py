#!/usr/bin/env python3
"""Мониторинг воздуха (Астана, Усть-Каменогорск): сбор → расчёт → история → дашборд → Telegram.

  python run.py                 # режим auto: сводка, если сейчас её окно (7:30, 13:00, 19:00) и её ещё не было,
                                # иначе проверка на резкий рост
  python run.py --mode daily    # принудительно отправить утреннюю сводку
  python run.py --mode day      # принудительно отправить дневную сводку
  python run.py --mode evening  # принудительно отправить вечернюю сводку
  python run.py --city oskemen  # только один город
  python run.py --mode check    # только проверка на резкий рост
  python run.py --no-send       # ничего не отправлять (локальная проверка)
"""
import argparse
import json
import os
import sys
from datetime import datetime

from air import snapshot, analysis, config, dashboard, sources, storage, telegram

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(ROOT, "docs")
# Окна сводок по времени Астаны: (не раньше, не позже). Если Actions опоздал или пропустил
# запуск, сводку отправит следующий запуск внутри окна; дважды за день одна сводка не придёт.
SLOTS = {
    "morning": ((7, 20), 12),   # ~7:30
    "day": ((12, 50), 18),      # ~13:00
    "evening": ((18, 50), 23),  # ~19:00
}


SHOT_HEIGHT = 240   # картинка в Telegram: только плитки городов сверху общей страницы


def in_window(slot, now):
    after, before = SLOTS[slot]
    return after <= (now.hour, now.minute) and now.hour < before


def dashboard_url():
    url = os.environ.get("DASHBOARD_URL", "").strip()
    if url:
        return url
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return "https://%s.github.io/%s/" % (owner.lower(), name)
    return ""


def build_report(src_list, history, now):
    by = {s["id"]: s for s in src_list}
    om = by.get("open_meteo")
    main, basis, used = analysis.choose_main(src_list)
    level = analysis.level_for(main)
    aqi = analysis.pm25_to_aqi(main)
    mean24 = analysis.mean_24h(history, now, main)
    day_mean, day_mean_basis = analysis.day_mean(history, om, now, main)
    pol = dict((om or {}).get("pollutants") or {})
    if main is not None:
        pol["pm25"] = main
    return {
        "now": now,
        "generated": now.strftime("%Y-%m-%d %H:%M"),
        "pm25": main, "basis": basis, "used": used,
        "level": level, "aqi": aqi, "aqi_name": analysis.aqi_name(aqi),
        "times_who": analysis.times(main, config.WHO_PM25_24H),
        "times_pdk": analysis.times(main, config.KZ_PDK_PM25_SS),
        "mean24": mean24,
        "day_mean": day_mean, "day_mean_basis": day_mean_basis,
        "model_mean24": analysis.model_mean_24h(om, now),
        "pollutants": pol,
        "advice": config.ADVICE.get(level["key"], ["Нет данных — ориентируйтесь на aqicn.org."]),
        "smog": analysis.smog_risk(om, now),
        "forecast": analysis.daily_forecast(om, now.strftime("%Y-%m-%d")),
        "discrepancies": analysis.discrepancies(src_list, main),
        "model_bias": (round(main / om["pm25"], 1)
                       if main and om and om.get("ok") and om.get("pm25") and used != ["open_meteo"] else None),
        "sources": src_list,
    }


def city_files(city):
    """Файлы данных города на сайте: у главного — прежние имена, у остальных — с суффиксом."""
    if city is config.CITIES[0]:
        return "data/history.csv", "data/latest.json"
    return "data/history-%s.csv" % city["slug"], "data/latest-%s.json" % city["slug"]


def city_url(base, city):
    """Все города на одной странице; ссылка на не-главный город открывает его вкладку (#slug)."""
    if not base or city is config.CITIES[0]:
        return base
    return base.split("#")[0] + "#" + city["slug"]


def city_state(state, city):
    """Состояние уведомлений по городу. Старые ключи верхнего уровня (до двух городов) — это Астана."""
    cities = state.setdefault("cities", {})
    if city["slug"] not in cities:
        cs = {}
        if city is config.CITIES[0]:
            for k in ("last_morning_date", "last_evening_date", "last_sent_pm25", "last_alert_time"):
                if k in state:
                    cs[k] = state.pop(k)
        cities[city["slug"]] = cs
    return cities[city["slug"]]


def slot_dates(state):
    """Когда какая сводка уже уходила. Раньше отметки хранились по городам — берём у главного."""
    if "slots" not in state:
        old = state.get("cities", {}).get(config.CITIES[0]["slug"], {})
        state["slots"] = {k: old.pop("last_%s_date" % k) for k in SLOTS if "last_%s_date" % k in old}
    return state["slots"]


def current_slot(state, now):
    """Сводка, которую пора отправить: её окно сейчас и сегодня её ещё не было."""
    today = now.strftime("%Y-%m-%d")
    for slot in SLOTS:
        if in_window(slot, now) and slot_dates(state).get(slot) != today:
            return slot
    return None


def process_city(city, args, now, state, base_url):
    print("\n==== %s" % city["name"])
    src_list = sources.run_all(city)
    for s in src_list:
        status = "ok  " if s["ok"] else "нет "
        print("%s %-38s PM2.5=%-6s %s" % (status, s["name"], s["pm25"], s["error"] or ""))

    history = storage.load_history(city)
    r = build_report(src_list, history, now)
    print("Итог: PM2.5=%s (%s) → %s, AQI %s, ×%s ВОЗ, ×%s ПДК; смог: %s"
          % (r["pm25"], r["basis"], r["level"]["name"], r["aqi"], r["times_who"], r["times_pdk"], r["smog"]["level"]))

    by = {s["id"]: s for s in src_list}
    w = ((by.get("open_meteo") or {}).get("weather") or {}).get("current") or {}
    row = {
        "time": r["generated"], "pm25": r["pm25"], "level": r["level"]["key"], "basis": r["basis"],
        "waqi": by["waqi"]["pm25"], "airkaz": by["airkaz"]["pm25"],
        "sensor_community": by["sensor_community"]["pm25"], "open_meteo": by["open_meteo"]["pm25"],
        "pm10": r["pollutants"].get("pm10"), "no2": r["pollutants"].get("no2"),
        "temp": w.get("temperature_2m"), "wind": w.get("wind_speed_10m"),
    }
    if args.no_send:
        # локальная проверка: историю в репозитории не трогаем, точку добавляем только в память
        history = history + [dict(row)]
    else:
        storage.append_history(row, city)
        history = storage.load_history(city)

    url = city_url(base_url, city)
    hist_file, latest_file = city_files(city)
    os.makedirs(os.path.join(DOCS, "data"), exist_ok=True)
    page = dashboard.render(r, history, url, city, files=(hist_file, latest_file))
    # отдельная страница города — только для картинки в Telegram, на сайт не выкладывается
    page_path = os.path.join(ROOT, "data", "_page-%s.html" % city["slug"])
    with open(page_path, "w", encoding="utf-8") as f:
        f.write(page)
    latest = {k: v for k, v in r.items() if k not in ("now", "sources")}
    latest["city"] = city["name"]
    latest["sources"] = [{k: v for k, v in s.items() if k not in ("hourly", "weather")} for s in src_list]
    with open(os.path.join(DOCS, latest_file), "w", encoding="utf-8") as f:
        json.dump(latest, f, ensure_ascii=False, indent=1, default=str)
    hp = storage.history_path(city)
    if os.path.exists(hp):
        with open(hp, encoding="utf-8") as fi, \
                open(os.path.join(DOCS, hist_file), "w", encoding="utf-8") as fo:
            fo.write(fi.read())

    # ---- резкий рост — отдельным коротким сообщением по городу (сводки — общие, в main)
    cs = city_state(state, city)
    if args.mode == "check" or (args.mode == "auto" and not current_slot(state, now)):
        reason = analysis.spike_alert(r["pm25"], cs, now)
        if reason:
            text = telegram.alert_message(r, reason, url, city)
            print("\n" + text + "\n")
            if not args.no_send and telegram.send(text):
                cs.update(last_alert_time=now.isoformat(), last_sent_pm25=r["pm25"])
        else:
            print("Резкого роста нет — алерт не нужен.")
    return city, r, page


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["auto", "daily", "day", "evening", "check"], default="auto")
    ap.add_argument("--no-send", action="store_true")
    ap.add_argument("--shot", action="store_true", help="сделать картинку дашборда и при --no-send")
    ap.add_argument("--city", help="только этот город (slug), например oskemen")
    args = ap.parse_args()

    now = sources.now_local().replace(second=0, microsecond=0)
    state = storage.load_state()
    base_url = dashboard_url()
    parts = []
    for city in config.CITIES:
        if args.city and city["slug"] != args.city:
            continue
        try:
            parts.append(process_city(city, args, now, state, base_url))
        except Exception as e:  # сбой одного города не должен лишать сводки другой
            print("Ошибка (%s): %s: %s" % (city["name"], type(e).__name__, e))
    if parts and not args.city:
        with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as f:
            f.write(dashboard.render_combined(parts))
        print("\nДашборд (все города на одной странице): docs/index.html")

    # ---- подписчики: кто нажал Start в боте или добавил его в группу
    new_subs = []
    if not args.no_send:
        new_subs = telegram.sync_subscribers(state)
    telegram.set_subscribers(state.get("subscribers", []))

    # ---- общая сводка по всем городам: одно сообщение, картинка — плитки городов
    mode = {"daily": "morning"}.get(args.mode, args.mode)
    if mode == "auto":
        mode = current_slot(state, now) or "check"
    if parts and mode in SLOTS:
        text = telegram.summary_message(parts, base_url, mode)
        print("\n" + text + "\n")
        shot = None
        if args.shot or not args.no_send:
            shot = snapshot.capture(os.path.join(DOCS, "index.html"),
                                    os.path.join(ROOT, "data", "_dashboard.png"), height=SHOT_HEIGHT)
            print("Картинка: %s" % shot)
        if not args.no_send and telegram.send_report(text, shot, "Воздух: Астана и Усть-Каменогорск") \
                and in_window(mode, now):
            # ручной запуск вне окна (проверка ночью) не засчитывается за сводку дня
            slot_dates(state)[mode] = now.strftime("%Y-%m-%d")
    elif parts and new_subs and not args.no_send:
        # новому подписчику — сразу текущая картина, не дожидаясь ближайшей сводки
        slot = "evening" if now.hour >= 18 else ("day" if now.hour >= 12 else "morning")
        telegram.send(telegram.summary_message(parts, base_url, slot), new_subs)
    if not args.no_send:
        storage.save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
