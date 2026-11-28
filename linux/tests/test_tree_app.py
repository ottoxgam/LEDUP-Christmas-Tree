#!/usr/bin/env python3
"""Tests for the web app, its shared core and the scheduled runner. The Bluetooth runner and
the sleep are stubbed, time is passed in, state lives in a temp folder, and the server runs on a free loopback port: nothing real is touched.

Run: python3 tests/test_tree_app.py   (from the linux/ folder; standard library only)
"""
import datetime
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "bin"))
import tree  # noqa: E402
import tree_app  # noqa: E402
import tree_core  # noqa: E402
import tree_icon  # noqa: E402
import tree_schedule  # noqa: E402

D = datetime.date(2030, 12, 5)


def at(h, m=0):
    return datetime.datetime.combine(D, datetime.time(h, m))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._real_settings = tree.load_settings()
        self._settings_path = tree.SETTINGS
        self._saved = (tree.STATE, tree.LOCK, tree.DISABLED, tree.LOG, tree.RUNNER, tree.SLEEP, tree_core.SCHEDULE, tree_app.log)
        tree.STATE = os.path.join(self.tmp, "state", "tree.json")
        tree.LOCK = os.path.join(self.tmp, "state", "tree.lock")
        tree.DISABLED = os.path.join(self.tmp, "state", "DISABLED")
        tree.LOG = os.path.join(self.tmp, "logs", "tree.log")
        tree_core.SCHEDULE = os.path.join(self.tmp, "state", "schedule.json")
        tree_app.log = lambda text: None
        self.calls = []
        self.fail = False
        tree.RUNNER = self.runner
        tree.SLEEP = lambda s: None
        self.use_style("published")

    def tearDown(self):
        tree.SETTINGS = self._settings_path
        (tree.STATE, tree.LOCK, tree.DISABLED, tree.LOG, tree.RUNNER, tree.SLEEP, tree_core.SCHEDULE, tree_app.log) = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def use_style(self, style):
        """Point tree.py at a temp copy of settings/tree.json with this send style (the real file's default is phone)."""
        path = os.path.join(self.tmp, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(self._real_settings, style=style), f)
        tree.SETTINGS = path

    def runner(self, cmd):
        self.calls.append(cmd)
        return (1, "no adapter") if self.fail and "add-adv" in cmd else (0, "ok")

    def sent(self):
        return len([c for c in self.calls if "add-adv" in c])

    def kill(self):
        os.makedirs(os.path.dirname(tree.DISABLED), exist_ok=True)
        open(tree.DISABLED, "w").close()


class CoreTest(Base):
    def test_buttons_come_from_the_settings_file(self):
        s = {"commands": {"power": {"cmd": "10"}, "a-b": {"cmd": "01", "label": "Nice A"},
                          "twinkle-mlt": {"cmd": "02", "label": "Twinkle multicolor", "group": "color", "unconfirmed": True, "hint": "maybe"},
                          "x": {"cmd": "03"}},
             "groups": [{"code": "color", "label": "Color modes"}]}
        self.assertEqual(tree_core.buttons(s), [
            {"code": "a-b", "label": "Nice A", "group": "main", "hint": "", "unconfirmed": False},
            {"code": "twinkle-mlt", "label": "Twinkle multicolor", "group": "color", "hint": "maybe", "unconfirmed": True},
            {"code": "x", "label": "X", "group": "main", "hint": "", "unconfirmed": False}])
        self.assertEqual(tree_core.groups(s), [{"code": "color", "label": "Color modes"}, {"code": "main", "label": "Main"}])

    def test_the_real_buttons_have_plain_names_and_groups(self):
        bs = tree_core.buttons()
        self.assertEqual([b["label"] for b in bs[:5]], ["Steady warm white", "Steady multicolor", "Twinkle warm white", "Slow fade warm white", "Slow fade multicolor"])
        self.assertEqual([b["label"] for b in bs[5:]], ["Slow color variable", "Fast flip", "Slow flip", "Slow fade colors", "Demo", "Dimmer", "Timer"])
        self.assertEqual([g["code"] for g in tree_core.groups()], ["main", "color", "extras"])
        self.assertEqual([b["code"] for b in bs if b["unconfirmed"]], [])
        self.assertNotIn("power", [b["code"] for b in bs])

    def test_power_sends_and_flips_the_guess(self):
        code, out = tree_core.act({"action": "power"})
        self.assertEqual((code, out["ok"]), (200, True))
        self.assertEqual(self.sent(), 1)
        self.assertEqual(tree_core.view()["power"], "on")
        tree_core.act({"action": "power"})
        self.assertEqual(tree_core.view()["power"], "off")

    def test_mode_is_remembered_as_last(self):
        tree_core.act({"action": "mode", "name": "twinkle-ww"})
        self.assertEqual(tree_core.view()["last"]["code"], "twinkle-ww")

    def test_unknown_mode_is_a_400_and_sends_nothing(self):
        code, out = tree_core.act({"action": "mode", "name": "disco"})
        self.assertEqual((code, out["ok"], self.sent()), (400, False, 0))

    def test_kill_switch_is_a_clear_409(self):
        self.kill()
        code, out = tree_core.act({"action": "power"})
        self.assertEqual((code, out["ok"], self.sent()), (409, False, 0))
        self.assertIn("kill switch", out["message"])
        self.assertTrue(tree_core.view()["killed"])

    def test_bluetooth_failure_is_a_502_with_the_reason(self):
        self.fail = True
        code, out = tree_core.act({"action": "power"})
        self.assertEqual((code, out["ok"]), (502, False))
        self.assertIn("Bluetooth", out["message"])
        self.assertEqual(tree_core.view()["power"], "unknown")      # a failed send never changes the guess

    def test_set_state_sends_nothing(self):
        for v in ("on", "off", "unknown"):
            code, out = tree_core.act({"action": "set-state", "value": v})
            self.assertEqual(code, 200)
            self.assertEqual(tree_core.view()["power"], v)
        self.assertEqual(self.calls, [])
        self.assertEqual(tree_core.act({"action": "set-state", "value": "maybe"})[0], 400)

    def test_unknown_action(self):
        self.assertEqual(tree_core.act({"action": "rm -rf"})[0], 400)


class ScheduleSaveTest(Base):
    def test_save_and_view(self):
        code, out = tree_core.act({"action": "schedule", "enabled": True, "on": "17:00", "off": "22:30", "on_mode": "steady-ww",
                                   "on_behaviour": "mode_only"}, now=at(8))
        self.assertEqual(code, 200)
        s = tree_core.view()["schedule"]
        self.assertEqual((s["enabled"], s["on"], s["off"], s["on_mode"], s["on_behaviour"]), (True, "17:00", "22:30", "steady-ww", "mode_only"))

    def test_times_are_optional(self):
        self.assertEqual(tree_core.act({"action": "schedule", "enabled": True, "on": "", "off": "23:00"}, now=at(8))[0], 200)
        self.assertEqual(tree_core.view()["schedule"]["on"], "")

    def test_bad_input_is_refused(self):
        for p in ({"on": "25:00"}, {"off": "7pm"}, {"on_mode": "disco"}, {"on_behaviour": "dance"}):
            p["action"] = "schedule"
            self.assertEqual(tree_core.act(p, now=at(8))[0], 400, p)

    def test_a_time_already_passed_today_waits_for_tomorrow(self):
        tree_core.act({"action": "schedule", "enabled": True, "on": "07:00", "off": "22:00"}, now=at(8))
        sched = tree_core.load_schedule()
        self.assertEqual(sched["fired"], {"on": D.isoformat()})
        tree_core.tick(at(8, 5), log=lambda m: None)
        self.assertEqual(self.sent(), 0)


class TickTest(Base):
    def save(self, **kw):
        s = dict(tree_core.DEFAULT_SCHEDULE, enabled=True, on="17:00", off="22:00", on_mode="steady-ww")
        s["fired"] = {}
        s.update(kw)
        tree_core.save_schedule(s)

    def modes_sent(self):
        return [c[-2] for c in self.calls if "add-adv" in c]

    def test_disabled_does_nothing(self):
        self.save(enabled=False)
        self.assertEqual(tree_core.tick(at(17, 1), log=lambda m: None), [])
        self.assertEqual(self.calls, [])

    def test_before_the_time_does_nothing(self):
        self.save()
        tree_core.tick(at(16, 59), log=lambda m: None)
        self.assertEqual(self.calls, [])

    def test_on_when_guessed_off_sends_power_then_the_mode(self):
        self.save()
        self.assertEqual(tree_core.tick(at(17, 0), log=lambda m: None), ["on"])
        self.assertEqual(self.sent(), 2)
        st = tree.load_state()
        self.assertEqual((st["power"], st["last"]["code"]), ("on", "steady-ww"))

    def test_on_when_guessed_on_sends_only_the_mode(self):
        self.save()
        tree.save_state({"power": "on"})
        tree_core.tick(at(17, 2), log=lambda m: None)
        self.assertEqual(self.sent(), 1)
        self.assertEqual(tree.load_state()["last"]["code"], "steady-ww")

    def test_mode_only_behaviour_skips_power(self):
        self.save(on_behaviour="mode_only")
        tree_core.tick(at(17, 0), log=lambda m: None)
        self.assertEqual(self.sent(), 1)
        self.assertEqual(tree.load_state().get("power"), None)

    def test_power_only_behaviour_skips_the_mode(self):
        self.save(on_behaviour="power_only")
        tree_core.tick(at(17, 0), log=lambda m: None)
        self.assertEqual(self.sent(), 1)
        self.assertEqual(tree.load_state()["power"], "on")

    def test_off_sends_power_only_when_guessed_on(self):
        self.save()
        tree.save_state({"power": "on"})
        self.assertEqual(tree_core.tick(at(22, 0), log=lambda m: None), ["off"])
        self.assertEqual((self.sent(), tree.load_state()["power"]), (1, "off"))

    def test_off_when_already_guessed_off_sends_nothing_but_counts_as_done(self):
        self.save()
        tree.save_state({"power": "off"})
        self.assertEqual(tree_core.tick(at(22, 0), log=lambda m: None), ["off"])
        self.assertEqual(self.sent(), 0)

    def test_once_a_day(self):
        self.save()
        tree_core.tick(at(17, 0), log=lambda m: None)
        n = len(self.calls)
        tree_core.tick(at(17, 1), log=lambda m: None)
        self.assertEqual(len(self.calls), n)
        tree_core.tick(at(17, 0) + datetime.timedelta(days=1), log=lambda m: None)
        self.assertGreater(len(self.calls), n)

    def test_missed_by_more_than_the_grace_is_skipped(self):
        self.save()
        tree_core.tick(at(17, 31), log=lambda m: None)
        self.assertEqual(self.calls, [])

    def test_failure_is_retried_on_the_next_tick(self):
        self.save()
        self.fail = True
        logs = []
        self.assertEqual(tree_core.tick(at(17, 0), log=logs.append), [])
        self.assertIn("FAILED", logs[0])
        self.fail = False
        self.assertEqual(tree_core.tick(at(17, 1), log=lambda m: None), ["on"])

    def test_kill_switch_blocks_the_scheduled_send(self):
        self.save()
        self.kill()
        self.assertEqual(tree_core.tick(at(17, 0), log=lambda m: None), [])
        self.assertEqual(self.sent(), 0)

    def test_runner_cli(self):
        self.save()
        self.assertEqual(tree_schedule.main(["show"]), 0)
        self.assertEqual(tree_schedule.main([]), 2)


class IconTest(unittest.TestCase):
    def test_png_and_svg(self):
        data = tree_icon.png(48)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("<svg", tree_icon.SVG)


class ServerTest(Base):
    def setUp(self):
        super().setUp()
        self.srv = tree_app.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = (r.status, dict(r.getheaders()), r.read())
        c.close()
        return out

    def post(self, body, **extra):
        h = {"Content-Type": "application/json", "X-Tree": "1"}
        h.update(extra)
        return self.req("POST", "/api/do", body, h)

    def test_page_is_a_standalone_dark_app(self):
        st, h, body = self.req("GET", "/")
        page = body.decode()
        self.assertEqual(st, 200)
        for needle in ("apple-mobile-web-app-capable", "apple-touch-icon", "rel=manifest", "viewport-fit=cover", "max(50px", "color-scheme"):
            self.assertIn(needle, page)
        self.assertNotIn("password", page.lower())

    def test_manifest_icons_and_worker(self):
        st, h, body = self.req("GET", "/manifest.webmanifest")
        m = json.loads(body)
        self.assertEqual((st, m["display"]), (200, "standalone"))
        for path in ("/icon-192.png", "/apple-touch-icon.png"):
            st, h, body = self.req("GET", path)
            self.assertEqual((st, body[:4]), (200, b"\x89PNG"))
        self.assertEqual(self.req("GET", "/icon.svg")[0], 200)
        self.assertIn("serviceWorker", self.req("GET", "/")[2].decode())
        self.assertEqual(self.req("GET", "/sw.js")[0], 200)
        self.assertEqual(self.req("GET", "/nope")[0], 404)

    def test_state_endpoint_lists_buttons(self):
        st, h, body = self.req("GET", "/api/state")
        v = json.loads(body)
        self.assertEqual(len(v["buttons"]), 12)
        self.assertEqual(len(v["groups"]), 3)
        self.assertEqual(v["style"], "published")      # the test settings copy says so
        self.assertEqual(v["power"], "unknown")

    def test_post_runs_a_command(self):
        st, h, body = self.post({"action": "mode", "name": "steady-mlt"})
        self.assertEqual((st, json.loads(body)["ok"]), (200, True))
        self.assertEqual(self.sent(), 1)

    def test_post_reports_kill_switch_and_bluetooth_errors(self):
        self.fail = True
        st, h, body = self.post({"action": "power"})
        self.assertEqual(st, 502)
        self.assertIn("Bluetooth", json.loads(body)["message"])
        self.kill()
        st, h, body = self.post({"action": "power"})
        self.assertEqual(st, 409)

    def test_post_guards(self):
        self.assertEqual(self.req("POST", "/api/do", {"action": "power"}, {"Content-Type": "application/json"})[0], 403)   # no app header
        self.assertEqual(self.post({"action": "power"}, **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post({"action": "power"}, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.post({"action": "power"}, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.req("POST", "/api/do", b"{bad", {"Content-Type": "application/json", "X-Tree": "1"})[0], 400)
        self.assertEqual(self.req("POST", "/api/do", b"[1]", {"Content-Type": "application/json", "X-Tree": "1"})[0], 400)
        self.assertEqual(self.req("POST", "/api/do", b"x" * 5000, {"Content-Type": "application/json", "X-Tree": "1"})[0], 413)
        self.assertEqual(self.req("POST", "/api/other", {}, {})[0], 405)
        self.assertEqual(self.req("PUT", "/api/do", {}, {})[0], 405)
        self.assertEqual(self.calls, [])

    def test_same_origin_post_is_accepted(self):
        st, h, body = self.post({"action": "set-state", "value": "on"}, Origin="http://127.0.0.1:%d" % self.port)
        self.assertEqual(st, 200)

    def test_binds_loopback_by_default(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
