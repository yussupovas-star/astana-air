#!/usr/bin/env python3
"""Мониторинг воздуха в Астане: сбор → расчёт → история → дашборд → Telegram.

  python run.py                 # режим auto: утренняя сводка (если ещё не было) или проверка на резкий рост
  python run.py --mode daily    # принудительно отправить утреннюю сводку
  python run.py --mode evening  # принудительно отправить вечернюю сводку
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
    "morning": ((7, 15), 13),
    "evening": ((19, 15), 23),
}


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
        "advice": config.ADVICE.get(level["key"], ["Нет данных — ориентируйтесь на aqicn.org/city/astana."]),
        "smog": analysis.smog_risk(om, now),
        "forecast": analysis.daily_forecast(om, now.strftime("%Y-%m-%d")),
        "discrepancies": analysis.discrepancies(src_list, main),
        "model_bias": (round(main / om["pm25"], 1)
                       if main and om and om.get("ok") and om.get("pm25") and used != ["open_meteo"] else None),
        "sources": src_list,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["auto", "daily", "evening", "check"], default="auto")
    ap.add_argument("--no-send", action="store_true")
    args = ap.parse_args()

    now = sources.now_local().replace(second=0, microsecond=0)
    src_list = sources.run_all()
    for s in src_list:
        status = "ok  " if s["ok"] else "нет "
        print("%s %-38s PM2.5=%-6s %s" % (status, s["name"], s["pm25"], s["error"] or ""))

    history = storage.load_history()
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
        storage.append_history(row)
        history = storage.load_history()

    url = dashboard_url()
    os.makedirs(os.path.join(DOCS, "data"), exist_ok=True)
    with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as f:
        f.write(dashboard.render(r, history, url))
    latest = {k: v for k, v in r.items() if k not in ("now", "sources")}
    latest["sources"] = [{k: v for k, v in s.items() if k not in ("hourly", "weather")} for s in src_list]
    with open(os.path.join(DOCS, "data", "latest.json"), "w", encoding="utf-8") as f:
        json.dump(latest, f, ensure_ascii=False, indent=1, default=str)
    if os.path.exists(storage.HISTORY):
        with open(storage.HISTORY, encoding="utf-8") as fi, \
                open(os.path.join(DOCS, "data", "history.csv"), "w", encoding="utf-8") as fo:
            fo.write(fi.read())
    print("Дашборд: docs/index.html")

    # ---- уведомления
    state = storage.load_state()
    today = now.strftime("%Y-%m-%d")
    mode = {"daily": "morning"}.get(args.mode, args.mode)
    if mode == "auto":
        mode = "check"
        for slot in SLOTS:
            if in_window(slot, now) and state.get("last_%s_date" % slot) != today:
                mode = slot

    if mode in SLOTS:
        text = telegram.daily_message(r, url, mode)
        print("\n" + text + "\n")
        shot = None
        if not args.no_send:
            shot = snapshot.capture(os.path.join(DOCS, "index.html"),
                                    os.path.join(ROOT, "data", "_dashboard.png"))
        if not args.no_send and telegram.send_report(text, shot) and in_window(mode, now):
            # ручной запуск вне окна (проверка ночью) не засчитывается за сводку дня
            state["last_%s_date" % mode] = today
            state["last_sent_pm25"] = r["pm25"]
    else:
        reason = analysis.spike_alert(r["pm25"], state, now)
        if reason:
            text = telegram.alert_message(r, reason, url)
            print("\n" + text + "\n")
            if not args.no_send and telegram.send(text):
                state.update(last_alert_time=now.isoformat(), last_sent_pm25=r["pm25"])
        else:
            print("Резкого роста нет — алерт не нужен.")
    if not args.no_send:
        storage.save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
