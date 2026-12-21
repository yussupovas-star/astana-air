"""Проверки без сети: python -m unittest discover tests"""
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

from air import analysis, config, sources


class AqiTest(unittest.TestCase):
    def test_epa_2024(self):
        self.assertEqual(analysis.pm25_to_aqi(9.0), 50)
        self.assertEqual(analysis.pm25_to_aqi(35.4), 100)
        self.assertEqual(analysis.pm25_to_aqi(55.4), 150)

    def test_waqi_inverse(self):
        self.assertAlmostEqual(analysis.aqi_to_pm25_legacy(50), 12.0, places=1)
        self.assertAlmostEqual(analysis.aqi_to_pm25_legacy(151), 55.5, places=1)

    def test_levels(self):
        self.assertEqual(analysis.level_for(15)["key"], "green")
        self.assertEqual(analysis.level_for(15.1)["key"], "yellow")
        self.assertEqual(analysis.level_for(60)["key"], "red")
        self.assertEqual(analysis.level_for(200)["key"], "maroon")


class MainChoiceTest(unittest.TestCase):
    def src(self, sid, pm, ok=True, stations=()):
        return {"id": sid, "name": sid, "ok": ok, "pm25": pm, "stations": list(stations)}

    def test_waqi_wins(self):
        v, _, used = analysis.choose_main([self.src("open_meteo", 18), self.src("waqi", 80)])
        self.assertEqual((v, used), (80, ["waqi"]))

    def test_single_cheap_sensor_never_main(self):
        v, _, used = analysis.choose_main([self.src("open_meteo", 18), self.src("sensor_community", 3)])
        self.assertEqual((v, used), (18, ["open_meteo"]))

    def test_few_airkaz_sensors_not_main(self):
        st = [{"pm25": v, "fresh": True} for v in (1.5, 145, 0.0)]
        v, _, used = analysis.choose_main([self.src("open_meteo", 22), self.src("airkaz", 1.5, stations=st)])
        self.assertEqual(used, ["open_meteo"])

    def test_discrepancy_flag(self):
        d = analysis.discrepancies([self.src("open_meteo", 18), self.src("waqi", 80)], 80)
        self.assertTrue([x for x in d if x["id"] == "open_meteo"][0]["flag"])


class DeadlineTest(unittest.TestCase):
    def test_hung_source_does_not_block(self):
        import time

        def slow(city):
            time.sleep(30)

        def fast(city):
            return {"id": "fast", "ok": True}
        with mock.patch.object(sources, "ALL", [(slow, "Медленный", "x"), (fast, "Быстрый", "x")]):
            t0 = time.monotonic()
            out = sources.run_all(deadline=1)
            self.assertLess(time.monotonic() - t0, 3)
        self.assertIn("не ответил", out[0]["error"])
        self.assertTrue(out[1]["ok"])


class EveningTest(unittest.TestCase):
    def test_day_mean_from_history(self):
        now = datetime(2026, 12, 19, 19, 30, tzinfo=sources.ASTANA_TZ)
        hist = [{"time": "2026-12-19 %02d:50" % h, "pm25": v} for h, v in ((8, 40), (12, 20))]
        hist.append({"time": "2026-12-18 22:50", "pm25": 500})   # вчера — не считается
        v, basis = analysis.day_mean(hist, None, now, 30)
        self.assertEqual((v, basis), (30.0, "по замерам за день"))

    def test_day_mean_falls_back_to_model(self):
        now = datetime(2026, 12, 19, 19, 30, tzinfo=sources.ASTANA_TZ)
        om = {"hourly": [{"time": "2026-12-19T%02d:00" % h, "pm25": 10.0} for h in range(24)]}
        self.assertEqual(analysis.day_mean([], om, now, 99), (10.0, "по модели"))

    def test_evening_text(self):
        from air import telegram
        lv = analysis.level_for(40)
        r = {"level": lv, "now": datetime(2026, 12, 19, 19, 30), "pm25": 40, "times_who": 2.7,
             "times_pdk": 1.1, "aqi": 112, "aqi_name": "x", "day_mean": 52.0, "day_mean_basis": "по замерам за день",
             "smog": {"level": "high", "text": "Высокий риск смога"}, "advice": ["a"], "discrepancies": [],
             "forecast": [{"date": "2026-12-19", "mean": 50, "level": lv},
                          {"date": "2026-12-20", "mean": 60, "level": analysis.level_for(60)}]}
        t = telegram.daily_message(r, "", "evening")
        self.assertIn("Вечер в Астане", t)
        self.assertIn("За день в среднем: 52 мкг/м³", t)
        self.assertIn("окна лучше закрыть", t)
        self.assertIn("завтра 🔴 60", t)
        self.assertNotIn("сегодня", t)


class SpikeTest(unittest.TestCase):
    def test_spike_daytime(self):
        now = datetime(2026, 12, 19, 14, 0, tzinfo=sources.ASTANA_TZ)
        self.assertIsNotNone(analysis.spike_alert(120, {"last_sent_pm25": 30}, now))
        self.assertIsNone(analysis.spike_alert(40, {"last_sent_pm25": 10}, now))

    def test_quiet_hours_and_cooldown(self):
        night = datetime(2026, 12, 19, 2, 0, tzinfo=sources.ASTANA_TZ)
        self.assertIsNone(analysis.spike_alert(120, {"last_sent_pm25": 30}, night))
        self.assertIsNotNone(analysis.spike_alert(200, {"last_sent_pm25": 30}, night))
        now = datetime(2026, 12, 19, 14, 0, tzinfo=sources.ASTANA_TZ)
        st = {"last_sent_pm25": 30, "last_alert_time": (now - timedelta(hours=2)).isoformat()}
        self.assertIsNone(analysis.spike_alert(120, st, now))


class WaqiParseTest(unittest.TestCase):
    """Разбор ответа WAQI на образце его формата (без сети и токена)."""

    def test_parse(self):
        t = sources.now_local().replace(minute=0, second=0, microsecond=0).isoformat()
        bounds = {"status": "ok", "data": [
            {"uid": 1, "lat": 51.15, "lon": 71.42, "aqi": "160", "station": {"name": "A"}},
            {"uid": 2, "lat": 51.10, "lon": 71.45, "aqi": "120", "station": {"name": "B"}},
        ]}
        feeds = {
            1: {"status": "ok", "data": {"city": {"name": "Astana, Станция A", "url": "u"},
                                          "time": {"iso": t}, "iaqi": {"pm25": {"v": 160}}}},
            2: {"status": "ok", "data": {"city": {"name": "Astana, Станция B", "url": "u"},
                                          "time": {"iso": t}, "iaqi": {"pm25": {"v": 120}}}},
        }

        def fake(url, **kw):
            if "map/bounds" in url:
                return bounds
            uid = int(url.split("@")[1].split("/")[0])
            return feeds[uid]

        with mock.patch.dict(os.environ, {"WAQI_TOKEN": "x"}), mock.patch.object(sources, "http_json", fake):
            s = sources.waqi(config.CITIES[0])
        self.assertTrue(s["ok"])
        self.assertEqual(len(s["stations"]), 2)
        # AQI 160 → ~73 мкг/м³, AQI 120 → ~43 мкг/м³ (старая шкала EPA), медиана ~58
        self.assertTrue(55 < s["pm25"] < 62, s["pm25"])


class WindowTest(unittest.TestCase):
    def test_night_manual_run_is_outside_morning(self):
        import run
        from datetime import datetime
        self.assertFalse(run.in_window("morning", datetime(2026, 12, 21, 1, 51)))
        self.assertTrue(run.in_window("morning", datetime(2026, 12, 21, 7, 20)))
        self.assertTrue(run.in_window("morning", datetime(2026, 12, 21, 11, 59)))
        self.assertFalse(run.in_window("morning", datetime(2026, 12, 21, 12, 0)))
        self.assertFalse(run.in_window("day", datetime(2026, 12, 21, 12, 40)))
        self.assertTrue(run.in_window("day", datetime(2026, 12, 21, 12, 55)))
        self.assertTrue(run.in_window("day", datetime(2026, 12, 21, 17, 59)))
        self.assertFalse(run.in_window("evening", datetime(2026, 12, 21, 18, 40)))
        self.assertTrue(run.in_window("evening", datetime(2026, 12, 21, 18, 55)))
        self.assertTrue(run.in_window("evening", datetime(2026, 12, 21, 19, 30)))
        self.assertFalse(run.in_window("evening", datetime(2026, 12, 21, 23, 0)))


class CitiesTest(unittest.TestCase):
    def test_old_state_moves_to_astana(self):
        import run
        from air import config
        st = {"last_morning_date": "2026-12-21", "last_sent_pm25": 5.4}
        cs = run.city_state(st, config.CITIES[0])
        self.assertEqual(cs, {"last_morning_date": "2026-12-21", "last_sent_pm25": 5.4})
        self.assertNotIn("last_morning_date", st)
        self.assertEqual(run.city_state(st, config.CITIES[1]), {})

    def test_urls_and_nav(self):
        import run
        from air import config
        ast, osk = config.CITIES[0], config.CITIES[1]
        self.assertEqual(run.city_url("https://x.github.io/astana-air/", osk),
                         "https://x.github.io/astana-air/oskemen/")
        self.assertEqual(run.city_url("https://x.github.io/astana-air/", ast), "https://x.github.io/astana-air/")
        self.assertIn('href="./oskemen/"', run.city_nav(ast))
        self.assertIn('href="../" ', run.city_nav(osk).replace(">", " >"))

    def test_day_title_has_city(self):
        from air import telegram, config
        lv = analysis.level_for(20)
        r = {"level": lv, "now": datetime(2026, 12, 21, 13, 0), "pm25": 20, "times_who": 1.3,
             "times_pdk": 0.6, "aqi": 68, "aqi_name": "x", "mean24": None,
             "smog": {"level": "low", "text": "ok"}, "advice": ["a"], "discrepancies": [], "forecast": []}
        t = telegram.daily_message(r, "", "day", config.CITIES[1])
        self.assertIn("День в Усть-Каменогорске", t)


if __name__ == "__main__":
    unittest.main()
