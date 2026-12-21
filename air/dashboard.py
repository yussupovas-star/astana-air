"""Генерация статической HTML-страницы дашборда (без внешних библиотек и JS-фреймворков)."""
import html
from collections import OrderedDict
from datetime import datetime, timedelta

from . import analysis, config

e = html.escape
MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
POLL_NAMES = OrderedDict([
    ("pm25", ("PM2.5", "мелкая пыль и дым, проникает в лёгкие и кровь")),
    ("pm10", ("PM10", "крупная пыль")),
    ("no2", ("NO₂", "диоксид азота, выхлопы и ТЭЦ")),
    ("so2", ("SO₂", "диоксид серы, сжигание угля")),
    ("co", ("CO", "угарный газ")),
])


def f0(v):
    return "—" if v is None else "%.0f" % v


def f1(v):
    return "—" if v is None else ("%.1f" % v).replace(".", ",")


def dlabel(date_str, with_wd=True):
    d = datetime.strptime(date_str[:10], "%Y-%m-%d")
    s = "%d %s" % (d.day, MONTHS[d.month - 1])
    return ("%s, %s" % (WD[d.weekday()], s)) if with_wd else s


def chip(pm25):
    lv = analysis.level_for(pm25)
    return '<span class="chip" style="background:%s;color:%s">%s</span>' % (lv["bg"], lv["fg"], f0(pm25))


# ------------------------------------------------------------------ график
def chart_svg(om, history, now):
    W, H, L, R, T, B = 720, 320, 44, 8, 14, 34
    start = now - timedelta(days=7)
    end = now + timedelta(days=4)
    span = (end - start).total_seconds()

    def x(t):
        return L + (W - L - R) * (t - start).total_seconds() / span

    model = []
    for h in (om or {}).get("hourly") or []:
        t = datetime.strptime(h["time"], "%Y-%m-%dT%H:%M").replace(tzinfo=now.tzinfo)
        if start <= t <= end:
            model.append((t, h["pm25"]))
    meas = []
    for r in history:
        if r.get("pm25") is None:
            continue
        t = datetime.strptime(r["time"], "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
        if t >= start:
            meas.append((t, r["pm25"]))
    vals = [v for _, v in model + meas]
    ymax = max([60.0] + [v * 1.1 for v in vals])
    ymax = ((int(ymax) // 20) + 1) * 20

    def y(v):
        return T + (H - T - B) * (1 - min(v, ymax) / ymax)

    out = ['<svg viewBox="0 0 %d %d" class="chart" role="img" aria-label="PM2.5 за 7 дней и прогноз">' % (W, H)]
    # цветные полосы уровней
    lo = 0.0
    for key, top, name, bg, fg in config.LEVELS:
        hi = min(top, ymax)
        if lo >= ymax:
            break
        out.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="%s" opacity=".13"/>'
                   % (L, y(hi), W - L - R, y(lo) - y(hi), bg))
        lo = top
    # сетка по оси Y
    step = 20 if ymax <= 120 else 50
    for v in range(0, int(ymax) + 1, step):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="grid"/>' % (L, W - R, y(v), y(v)))
        out.append('<text x="%d" y="%.1f" class="ax" text-anchor="end">%d</text>' % (L - 4, y(v) + 6, v))
    # нормы
    for v, label in ((config.WHO_PM25_24H, "ВОЗ 15"), (config.KZ_PDK_PM25_SS, "ПДК РК 35")):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" class="norm"/>' % (L, W - R, y(v), y(v)))
        out.append('<text x="%d" y="%.1f" class="normt">%s</text>' % (L + 4, y(v) - 3, label))
    # дни по оси X
    d = start.replace(hour=0, minute=0) + timedelta(days=1)
    while d < end:
        xx = x(d)
        out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" class="grid"/>' % (xx, xx, T, H - B))
        out.append('<text x="%.1f" y="%d" class="ax" text-anchor="middle">%d.%02d</text>'
                   % (xx + (W - L - R) / 22, H - 10, d.day, d.month))
        d += timedelta(days=1)
    # «сейчас»
    out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" class="now"/>' % (x(now), x(now), T, H - B))
    out.append('<text x="%.1f" y="%d" class="ax" text-anchor="middle">сейчас</text>' % (x(now), T + 16))
    # модель: прошлое сплошной, будущее пунктиром
    past = [(t, v) for t, v in model if t <= now]
    fut = [(t, v) for t, v in model if t >= now - timedelta(hours=1)]
    for seg, cls in ((past, "model"), (fut, "model fut")):
        if len(seg) > 1:
            pts = " ".join("%.1f,%.1f" % (x(t), y(v)) for t, v in seg)
            out.append('<polyline points="%s" class="%s"/>' % (pts, cls))
    # замеры: точки цвета уровня
    for t, v in meas:
        lv = analysis.level_for(v)
        out.append('<circle cx="%.1f" cy="%.1f" r="5" fill="%s" stroke="#fff" stroke-width="1"><title>%s: %s мкг/м³</title></circle>'
                   % (x(t), y(v), lv["bg"], t.strftime("%d.%m %H:%M"), f0(v)))
    out.append("</svg>")
    return "\n".join(out)


# ----------------------------------------------------------- дни истории
def daily_history(om, history, now, days=14):
    meas = OrderedDict()
    for r in history:
        if r.get("pm25") is not None:
            meas.setdefault(r["time"][:10], []).append(r["pm25"])
    model = OrderedDict()
    for h in (om or {}).get("hourly") or []:
        if h["time"][:10] < now.strftime("%Y-%m-%d"):
            model.setdefault(h["time"][:10], []).append(h["pm25"])
    out = []
    for i in range(days, 0, -1):
        dd = (now - timedelta(days=i)).strftime("%Y-%m-%d")
        if len(meas.get(dd, [])) >= 4:
            v, kind = sum(meas[dd]) / len(meas[dd]), "замер"
        elif len(model.get(dd, [])) >= 20:
            v, kind = sum(model[dd]) / len(model[dd]), "модель"
        else:
            continue
        out.append({"date": dd, "mean": round(v, 1), "kind": kind})
    return out


# ----------------------------------------------------------------- страница
def render(r, history, url, city=None, nav="", files=("data/history.csv", "data/latest.json")):
    now = r["now"]
    lv = r["level"]
    by = {s["id"]: s for s in r["sources"]}
    om = by.get("open_meteo")

    # загрязнители
    prow = []
    for k, (name, desc) in POLL_NAMES.items():
        v = r["pollutants"].get(k)
        if v is None:
            continue
        mr, ss = config.KZ_PDK.get(k, (None, None))
        who = config.WHO_24H.get(k)
        tw = analysis.times(v, who) if who else None
        tp = analysis.times(v, ss) if ss else None
        bad = (tp or 0) > 1
        warn = (tw or 0) > 1
        cls = "bad" if bad else ("warn" if warn else "okv")
        src_note = " · главный показатель" if k == "pm25" else " · модель"
        prow.append(
            '<tr><td><b>%s</b><small>%s%s</small></td><td class="num">%s</td>'
            '<td class="num %s">×%s</td><td class="num %s">×%s</td></tr>'
            % (name, e(desc), src_note, f1(v) if v < 100 else f0(v),
               "bad" if (tw or 0) > 1 else "okv", f1(tw), cls if bad else "okv", f1(tp)))

    # прогноз
    fc = []
    for i, d in enumerate(r["forecast"]):
        name = ["Сегодня", "Завтра"][i] if i < 2 else dlabel(d["date"]).split(",")[0].capitalize()
        fl = d["level"]
        fc.append('<div class="fc" style="background:%s;color:%s"><div class="fcd">%s</div>'
                  '<div class="fcv">%s</div><div class="fcs">макс %s · ×%s ВОЗ</div></div>'
                  % (fl["bg"], fl["fg"], e(name), f0(d["mean"]), f0(d["max"]), f1(d["times_who"])))

    # районы / станции
    st = []
    for sid in ("waqi", "airkaz", "sensor_community"):
        s = by.get(sid) or {}
        for x in s.get("stations") or []:
            if x.get("fresh") and x.get("pm25") is not None and not x.get("indoor"):
                st.append((x["pm25"], x.get("name") or "?", s["name"].split(" (")[0], x.get("updated")))
    st.sort(reverse=True)
    if st:
        st_html = "".join('<li>%s<span class="stn">%s<small>%s · %s</small></span></li>'
                          % (chip(v), e(n), e(src), e(u or "")) for v, n, src, u in st)
        st_html = '<ul class="stations">%s</ul>' % st_html
    else:
        st_html = '<p class="muted">Сейчас нет свежих данных по районам.</p>'
    notes = []
    if by.get("airkaz") and by["airkaz"].get("error"):
        notes.append("AirKaz: " + by["airkaz"]["error"] + ".")
    if by.get("waqi") and not by["waqi"]["ok"]:
        notes.append("WAQI: " + (by["waqi"].get("error") or "нет данных") + ".")
    if notes:
        st_html += '<p class="muted small">%s</p>' % "<br>".join(e(n) for n in notes)

    # источники и расхождения
    disc = {d["id"]: d for d in r["discrepancies"]}
    srows = []
    for s in r["sources"]:
        d = disc.get(s["id"])
        if s["id"] == "kazhydromet":
            val = ('<a href="%s">бюллетень %s</a>' % (e(s["bulletin_url"], quote=True), e(s["bulletin_date"][:5]))
                   if s["ok"] else "—")
            diff = ""
        else:
            val = f0(s["pm25"]) if s["pm25"] is not None else "—"
            diff = ""
            if d and r["pm25"] and s["id"] not in r["used"][:1]:
                diff = '<span class="%s">%s%s</span>' % ("bad" if d["flag"] else "muted",
                                                        "+" if d["diff"] > 0 else "", f0(d["diff"]))
        status = ('<span class="okv">●</span>' if s["ok"] else '<span class="bad">●</span>')
        note = s.get("note") or s.get("error") or ""
        name = ('<a href="%s">%s</a>' % (e(s["url"], quote=True), e(s["name"]))) if s.get("url") else e(s["name"])
        srows.append('<li><div class="srow"><span>%s %s</span><span class="num">%s %s</span></div>'
                     '<small>%s</small></li>' % (status, name, val, diff, e(note)))
    flagged = [d for d in r["discrepancies"] if d["flag"]]
    disc_note = ""
    if flagged:
        disc_note = ('<p class="warnbox">⚡ Источники сильно расходятся: %s. Модель Open-Meteo часто '
                     'не видит локальный смог от ТЭЦ и печей, а дешёвые датчики завышают при влажности.</p>'
                     % e(", ".join("%s — %s" % (d["name"].split(" (")[0], f0(d["pm25"])) for d in flagged)))

    # история по дням
    dh = daily_history(om, history, now)
    dh_html = "".join(
        '<li><span class="dd">%s</span><span class="bar"><i style="width:%.0f%%;background:%s"></i></span>'
        '<span class="dv">%s</span><span class="dk">%s · ×%s ВОЗ</span></li>'
        % (dlabel(x["date"]), min(100, x["mean"] / max(60, max(y["mean"] for y in dh)) * 100),
           analysis.level_for(x["mean"])["bg"], f0(x["mean"]), x["kind"],
           f1(analysis.times(x["mean"], config.WHO_PM25_24H)))
        for x in reversed(dh)) if dh else "<li class='muted'>История накапливается.</li>"

    days_note = ""
    if any(x["kind"] == "модель" for x in dh):
        days_note = ('<p class="small muted">Среднее за сутки. Дни без замеров (пока не накопилась '
                     'история запусков) посчитаны по модели Open-Meteo.</p>')

    smog = r["smog"]
    smog_cls = {"high": "risk-high", "moderate": "risk-mod", "low": "risk-low"}.get(smog["level"], "risk-low")
    wcur = ((om or {}).get("weather") or {}).get("current") or {}
    weather = ""
    if wcur:
        weather = "%s°C, ветер %s м/с" % (f0(wcur.get("temperature_2m")), f1(wcur.get("wind_speed_10m")))

    mean_line = ""
    if r.get("mean24") is not None:
        mean_line = "За 24 ч в среднем %s мкг/м³ — ×%s нормы ВОЗ" % (
            f0(r["mean24"]), f1(analysis.times(r["mean24"], config.WHO_PM25_24H)))
    elif r.get("model_mean24") is not None:
        mean_line = "За 24 ч по модели в среднем %s мкг/м³" % f0(r["model_mean24"])

    return TEMPLATE.format(
        city_in=e((city or config.CITIES[0])["in"]), nav=nav, hist_href=files[0], latest_href=files[1],
        bg=lv["bg"], fg=lv["fg"], level=e(lv["name"]), pm25=f0(r["pm25"]),
        tw=f1(r["times_who"]), tp=f1(r["times_pdk"]), aqi=r["aqi"] if r["aqi"] is not None else "—",
        aqi_name=e(r["aqi_name"]), basis=e(r["basis"]), mean_line=e(mean_line),
        updated="%d %s %s" % (now.day, MONTHS[now.month - 1], now.strftime("%H:%M")),
        weather=e(weather),
        advice="".join("<li>%s</li>" % e(a) for a in r["advice"]),
        smog_cls=smog_cls, smog_text=e(smog["text"]),
        smog_meta=e("ближайшие 24 ч: часов штиля %s, мин. %s°C" % (smog.get("calm_hours", "—"), smog.get("tmin", "—")))
        if smog.get("calm_hours") is not None else "",
        poll_rows="".join(prow), forecast="".join(fc) or "<p class='muted'>Нет прогноза.</p>",
        bias_note=('<p class="warnbox">Сейчас модель занижает в ×%s раза относительно станций — '
                   'реальные значения, скорее всего, будут выше прогноза.</p>' % f1(r["model_bias"]))
        if (r.get("model_bias") or 0) >= 1.5 else "",
        chart=chart_svg(om, history, now), stations=st_html, src_rows="".join(srows),
        disc_note=disc_note, days=dh_html, days_note=days_note,
        legend="".join('<span><i style="background:%s"></i>%s</span>' % (bg, e(n))
                       for _, _, n, bg, _ in config.LEVELS),
    )


TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="{bg}">
<title>Воздух {city_in}: {pm25} мкг/м³ — {level}</title>
<style>
:root {{ --ink:#16181d; --mut:#646b78; --line:#e4e6eb; --card:#fff; --page:#f3f4f7; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font:16px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif; color:var(--ink); background:var(--page); }}
a {{ color:#1d5fd1; }}
.hero {{ background:{bg}; color:{fg}; padding:22px 18px 26px; padding-top:max(22px, env(safe-area-inset-top)); }}
.wrap {{ max-width:860px; margin:0 auto; }}
.nav {{ display:flex; gap:8px; margin-bottom:14px; flex-wrap:wrap; }}
.nav a {{ color:inherit; text-decoration:none; font-size:14px; font-weight:600; padding:6px 12px; border-radius:999px; background:rgba(255,255,255,.18); }}
.nav a.on {{ background:rgba(255,255,255,.92); color:#16181d; }}
.city {{ font-size:15px; opacity:.85; display:flex; justify-content:space-between; gap:12px; flex-wrap:wrap; }}
.big {{ display:flex; align-items:flex-end; gap:14px; margin-top:10px; flex-wrap:wrap; }}
.val {{ font-size:84px; font-weight:800; line-height:.9; letter-spacing:-2px; }}
.unit {{ font-size:15px; opacity:.85; padding-bottom:8px; }}
.lvl {{ font-size:26px; font-weight:700; margin-top:10px; }}
.times {{ display:flex; gap:10px; margin-top:14px; flex-wrap:wrap; }}
.times div {{ background:rgba(255,255,255,.2); border-radius:12px; padding:8px 12px; font-size:14px; }}
.times b {{ font-size:22px; display:block; }}
.sub {{ font-size:13px; opacity:.85; margin-top:12px; }}
main {{ padding:14px 12px 40px; }}
.card {{ background:var(--card); border-radius:16px; padding:16px; margin:0 0 12px; box-shadow:0 1px 2px rgba(0,0,0,.05); }}
h2 {{ font-size:17px; margin:0 0 10px; }}
.advice {{ margin:0; padding-left:20px; }} .advice li {{ margin:4px 0; }}
.risk {{ border-left:6px solid; }} .risk-high {{ border-color:#d62828; background:#fff1f1; }}
.risk-mod {{ border-color:#f07b16; background:#fff7ef; }} .risk-low {{ border-color:#1f9d55; }}
.small,small {{ font-size:12.5px; }} .muted {{ color:var(--mut); }}
table {{ width:100%; border-collapse:collapse; }}
td,th {{ padding:8px 4px; border-top:1px solid var(--line); vertical-align:top; text-align:left; }}
th {{ font-size:12px; color:var(--mut); font-weight:600; border-top:0; }}
td small {{ display:block; color:var(--mut); }}
.num {{ text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }}
.bad {{ color:#c01f1f; font-weight:700; }} .warn {{ color:#b75f00; font-weight:700; }} .okv {{ color:#1f9d55; }}
.fcs-row {{ display:grid; grid-template-columns:repeat(5,1fr); gap:8px; }}
.fc {{ border-radius:12px; padding:10px 8px; text-align:center; }}
.fcd {{ font-size:13px; font-weight:600; }} .fcv {{ font-size:28px; font-weight:800; }} .fcs {{ font-size:11px; opacity:.9; }}
.chart {{ width:100%; height:auto; display:block; }}
.chart .grid {{ stroke:#e9ebef; stroke-width:1; }} .chart .ax {{ font-size:17px; fill:#7b818c; }}
.chart .norm {{ stroke:#555; stroke-dasharray:4 3; stroke-width:1; }} .chart .normt {{ font-size:16px; fill:#444; }}
.chart .now {{ stroke:#16181d; stroke-width:1; stroke-dasharray:2 2; }}
.chart .model {{ fill:none; stroke:#3b4a66; stroke-width:1.6; }} .chart .fut {{ stroke-dasharray:5 4; opacity:.75; }}
.legend {{ display:flex; flex-wrap:wrap; gap:6px 14px; font-size:12px; color:var(--mut); margin-top:8px; }}
.legend i {{ display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:5px; vertical-align:-1px; }}
.chip {{ display:inline-block; min-width:46px; text-align:center; border-radius:9px; padding:3px 8px; font-weight:800; margin-right:10px; }}
.stations {{ list-style:none; margin:0; padding:0; }} .stations li {{ display:flex; align-items:center; padding:7px 0; border-top:1px solid var(--line); }}
.stations li:first-child {{ border-top:0; }} .stn small {{ display:block; color:var(--mut); }}
.days {{ list-style:none; padding:0; margin:0; }}
.days li {{ display:grid; grid-template-columns:96px 1fr 38px 92px; gap:8px; align-items:center; padding:4px 0; font-size:14px; }}
.bar {{ background:#eef0f3; border-radius:6px; height:12px; overflow:hidden; }} .bar i {{ display:block; height:100%; border-radius:6px; }}
.dv {{ text-align:right; font-weight:700; font-variant-numeric:tabular-nums; }} .dk {{ color:var(--mut); font-size:12px; }}
.sources {{ list-style:none; margin:0; padding:0; }} .sources li {{ padding:9px 0; border-top:1px solid var(--line); }}
.sources li:first-child {{ border-top:0; }} .sources small {{ display:block; color:var(--mut); margin-top:2px; }}
.srow {{ display:flex; justify-content:space-between; gap:12px; align-items:baseline; }} .srow .num {{ font-weight:700; }}
.warnbox {{ background:#fff7e6; border:1px solid #f3d18b; border-radius:10px; padding:10px 12px; font-size:14px; }}
footer {{ font-size:12.5px; color:var(--mut); padding:4px 6px; }}
@media (max-width:560px) {{
  .val {{ font-size:72px; }} .lvl {{ font-size:22px; }}
  .fcs-row {{ grid-template-columns:repeat(3,1fr); }}
  .days li {{ grid-template-columns:84px 1fr 32px; }} .dk {{ display:none; }}
  td,th {{ padding:7px 2px; }}
}}
</style>
</head>
<body>
<header class="hero"><div class="wrap">
  {nav}
  <div class="city"><span><b>Воздух {city_in}</b> · {updated}</span><span>{weather}</span></div>
  <div class="big"><div class="val">{pm25}</div><div class="unit">мкг/м³ PM2.5<br>AQI (США) {aqi} · {aqi_name}</div></div>
  <div class="lvl">{level}</div>
  <div class="times">
    <div><b>×{tw}</b>нормы ВОЗ (15)</div>
    <div><b>×{tp}</b>ПДК РК сут. (35)</div>
  </div>
  <div class="sub">{mean_line}<br>Основа: {basis}</div>
</div></header>
<main class="wrap">
  <section class="card"><h2>Что делать</h2><ul class="advice">{advice}</ul></section>
  <section class="card risk {smog_cls}"><h2>Риск смога (инверсия)</h2><div>{smog_text}</div><div class="small muted">{smog_meta}</div></section>
  <section class="card"><h2>Прогноз PM2.5 (модель, среднее за день)</h2><div class="fcs-row">{forecast}</div>{bias_note}
    <p class="small muted">Прогноз Open-Meteo/CAMS. Модель зимой часто занижает локальный смог, ориентируйтесь на тенденцию.</p></section>
  <section class="card"><h2>7 дней и прогноз</h2>{chart}
    <div class="legend">{legend}</div>
    <p class="small muted">Линия — модель Open-Meteo (пунктир — прогноз), точки — главное значение на момент каждого запуска.</p></section>
  <section class="card"><h2>Загрязнители сейчас</h2>
    <table><tr><th></th><th class="num">мкг/м³</th><th class="num">ВОЗ</th><th class="num">ПДК РК</th></tr>{poll_rows}</table>
    <p class="small muted">Кратность к среднесуточным нормам: ВОЗ 2021 и ПДК РК (приказ ҚР ДСМ-70 от 02.08.2022).</p></section>
  <section class="card"><h2>По районам</h2>{stations}</section>
  <section class="card"><h2>Источники и расхождения</h2>{disc_note}
    <ul class="sources">{src_rows}</ul>
    <p class="small muted">Справа — PM2.5 в мкг/м³ и разница с главным значением.</p></section>
  <section class="card"><h2>По дням</h2><ul class="days">{days}</ul>{days_note}</section>
  <footer>Данные: Open-Meteo (CAMS), WAQI/aqicn.org, Sensor.Community, AirKaz.org, Казгидромет. Не является официальным предупреждением. История: <a href="{hist_href}">history.csv</a>, <a href="{latest_href}">latest.json</a>.</footer>
</main>
</body>
</html>
"""


def _between(text, a, b):
    i = text.index(a) + len(a)
    return text[i:text.index(b, i)]


def render_combined(parts):
    """Одна страница на все города: плитки-сводки сверху, ниже подробности выбранного города.
    parts: список (city, r, html одиночной страницы города). Переключение без перехода по ссылке,
    город запоминается в адресе (#oskemen), чтобы ссылка из Telegram открывала нужный."""
    e = html.escape
    css = _between(parts[0][2], "<style>", "</style>")
    tiles, panes = [], []
    for i, (city, r, page) in enumerate(parts):
        lv = r["level"]
        tiles.append(
            '<a class="tile%s" href="#%s" data-city="%s" style="background:%s;color:%s">'
            '<span class="tn">%s</span><span class="tv">%s</span><span class="tu">мкг/м³ PM2.5</span>'
            '<span class="tl">%s</span><span class="tx">×%s ВОЗ · ×%s ПДК РК</span></a>'
            % (" on" if i == 0 else "", city["slug"], city["slug"], lv["bg"], lv["fg"], e(city["name"]),
               f0(r["pm25"]), e(lv["name"]), f1(r["times_who"]), f1(r["times_pdk"])))
        panes.append('<div class="pane" id="%s"%s>%s</div>'
                     % (city["slug"], "" if i == 0 else " hidden", _between(page, "<body>", "</body>")))
    now = parts[0][1]["now"]
    return COMBINED.format(
        css=css, tiles="".join(tiles), panes="".join(panes),
        updated="%d %s %s" % (now.day, MONTHS[now.month - 1], now.strftime("%H:%M")),
        names=e(" и ".join(c["name"] for c, _, _ in parts)),
        title=e(" · ".join("%s %s" % (c["name"], f0(r["pm25"])) for c, r, _ in parts)),
    )


COMBINED = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#16181d">
<title>Воздух: {title} мкг/м³</title>
<style>{css}
.top {{ background:#16181d; color:#fff; padding:18px 12px 14px; padding-top:max(18px, env(safe-area-inset-top)); }}
.top h1 {{ font-size:18px; margin:0 0 2px; }} .top p {{ margin:0 0 12px; font-size:13px; opacity:.7; }}
.tiles {{ display:grid; grid-template-columns:1fr 1fr; gap:10px; }}
.tile {{ display:flex; flex-direction:column; border-radius:16px; padding:12px 14px; text-decoration:none; outline:3px solid transparent; outline-offset:2px; }}
.tile.on {{ outline-color:#fff; }}
.tn {{ font-size:14px; font-weight:700; }} .tv {{ font-size:44px; font-weight:800; line-height:1; margin-top:6px; letter-spacing:-1px; }}
.tu {{ font-size:12px; opacity:.85; }} .tl {{ font-size:15px; font-weight:700; margin-top:6px; }} .tx {{ font-size:12px; opacity:.9; }}
.pane[hidden] {{ display:none; }}
@media (max-width:560px) {{ .tv {{ font-size:38px; }} .tn {{ font-size:13px; }} }}
</style>
</head>
<body>
<div class="top"><div class="wrap">
  <h1>Воздух: {names}</h1><p>Обновлено {updated} · нажмите на город, чтобы открыть подробности</p>
  <div class="tiles">{tiles}</div>
</div></div>
{panes}
<script>
(function () {{
  function show(slug) {{
    var panes = document.querySelectorAll('.pane'), tiles = document.querySelectorAll('.tile'), found = false;
    panes.forEach(function (p) {{ if (p.id === slug) found = true; }});
    if (!found) slug = panes[0].id;
    panes.forEach(function (p) {{ p.hidden = p.id !== slug; }});
    tiles.forEach(function (t) {{ t.classList.toggle('on', t.dataset.city === slug); }});
  }}
  document.querySelectorAll('.tile').forEach(function (t) {{
    t.addEventListener('click', function (ev) {{
      ev.preventDefault(); history.replaceState(null, '', '#' + t.dataset.city); show(t.dataset.city);
    }});
  }});
  window.addEventListener('hashchange', function () {{ show(location.hash.slice(1)); }});
  show(location.hash.slice(1));
}})();
</script>
</body>
</html>
"""
