"""История замеров (CSV в репозитории) и состояние уведомлений (JSON)."""
import csv
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
HISTORY = os.path.join(DATA, "history.csv")
STATE = os.path.join(DATA, "state.json")

FIELDS = ["time", "pm25", "level", "basis", "waqi", "airkaz", "sensor_community",
          "open_meteo", "pm10", "no2", "temp", "wind"]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def history_path(city=None):
    return os.path.join(DATA, city["history"]) if city else HISTORY


def load_history(city=None):
    path = history_path(city)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in FIELDS[4:] + ["pm25"]:
            r[k] = _num(r.get(k))
    return rows


def append_history(row, city=None):
    path = history_path(city)
    os.makedirs(DATA, exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in FIELDS})


def load_state():
    if not os.path.exists(STATE):
        return {}
    with open(STATE, encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    os.makedirs(DATA, exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
