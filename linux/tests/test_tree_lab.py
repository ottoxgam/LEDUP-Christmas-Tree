#!/usr/bin/env python3
"""Tests for the Lab page: the codec, the raw send path, the notes store and its pre-fill, the API and the page .
The Bluetooth runner and the sleep are stubbed and state lives in a temp folder: nothing real is sent.

Run: python3 tests/test_tree_lab.py   (from the linux/ folder; standard library only)
"""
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
import ledup_codec  # noqa: E402
import tree  # noqa: E402
import tree_app  # noqa: E402
import tree_core  # noqa: E402
import tree_lab  # noqa: E402


class Base(unittest.TestCase):
    STYLE = "published"      # the old tests are about the published style; the phone-style tests set STYLE = "phone"
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._real_settings = tree.load_settings()
        self._settings_path = tree.SETTINGS
        self._saved = (tree.STATE, tree.LOCK, tree.DISABLED, tree.LOG, tree.RUNNER, tree.SLEEP, tree.RANDINT, tree_lab.NOTES, tree_lab.APP_LOG, tree_app.log)
        tree.STATE = os.path.join(self.tmp, "state", "tree.json")
        tree.LOCK = os.path.join(self.tmp, "state", "tree.lock")
        tree.DISABLED = os.path.join(self.tmp, "state", "DISABLED")
        tree.LOG = os.path.join(self.tmp, "logs", "tree.log")
        tree_lab.NOTES = os.path.join(self.tmp, "state", "lab-notes.json")
        tree_lab.APP_LOG = os.path.join(self.tmp, "logs", "tree-app.log")
        tree_app.log = lambda text: None
        self.calls = []
        tree.RUNNER = lambda cmd: (self.calls.append(cmd), (0, ""))[1]
        tree.SLEEP = lambda s: None
        self.use_style(self.STYLE)

    def tearDown(self):
        tree.SETTINGS = self._settings_path
        (tree.STATE, tree.LOCK, tree.DISABLED, tree.LOG, tree.RUNNER, tree.SLEEP, tree.RANDINT, tree_lab.NOTES, tree_lab.APP_LOG, tree_app.log) = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def use_style(self, style):
        """Point tree.py at a temp copy of settings/tree.json with this send style (the real file's default is phone)."""
        path = os.path.join(self.tmp, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(self._real_settings, style=style), f)
        tree.SETTINGS = path

    def adverts(self):
        return [c[c.index("-d") + 1] for c in self.calls if "add-adv" in c]


class PressTest(Base):
    def press(self, code, n=1, **kw):
        for _ in range(n):
            self.assertTrue(tree_lab.record_press(code, **kw))

    def test_presses_are_counted_with_the_last_time(self):
        import datetime
        self.press(0x50, 2, now=datetime.datetime(2026, 11, 27, 21, 0, 0))
        self.press(0x50, now=datetime.datetime(2026, 11, 27, 21, 5, 0))
        self.assertEqual(tree_lab.presses()["0x50"], {"n": 3, "last": "2026-11-27T21:05:00"})
        e = tree_lab.notes()["0x50"]
        self.assertEqual((e["presses"], e["last_press"], e["assumed"]), (3, "2026-11-27T21:05:00", "firm"))
        self.assertEqual(e["assumed_text"], "heard, no effect (assumed: pressed 3 times, no note)")
        self.assertEqual(e["verdict"], "")
        self.assertFalse(tree_lab.record_press("zz"))

    def test_once_is_weaker_than_twice_and_unpressed_stays_untested(self):
        self.press(0x51)
        self.press(0x52, 2)
        n = tree_lab.notes()
        self.assertEqual((n["0x51"]["assumed"], n["0x51"]["assumed_text"]), ("weak", "probably no effect, pressed once"))
        self.assertEqual(n["0x52"]["assumed"], "firm")
        self.assertEqual(n["0x53"]["assumed"], "")

    def test_his_own_verdict_or_note_wins(self):
        self.press(0x54, 3)
        self.press(0x55, 3)
        self.press(0x56, 3)
        tree_lab.save(0x54, {"verdict": "bright"})
        tree_lab.save(0x55, {"note": "ticks"})
        tree_lab.save(0x56, {"verdict": "", "note": ""})       # saved but empty (only arg changed): still assumed
        n = tree_lab.notes()
        self.assertEqual((n["0x54"]["assumed"], n["0x54"]["verdict"]), ("", "bright"))
        self.assertEqual((n["0x55"]["assumed"], n["0x55"]["note"]), ("", "ticks"))
        self.assertEqual(n["0x56"]["assumed"], "firm")
        self.assertEqual(n["0x54"]["presses"], 3)       # saving keeps the counts

    def test_app_buttons_keep_their_label_and_other_guesses_become_assumed(self):
        self.press(0x16, 3)
        self.press(0x1D, 2)
        self.press(0x02)
        n = tree_lab.notes()
        self.assertEqual((n["0x16"]["assumed"], n["0x16"]["verdict"]), ("", "same"))
        self.assertIn("app button: Steady warm white", n["0x16"]["note"])
        self.assertEqual((n["0x1d"]["assumed"], n["0x1d"]["verdict"], n["0x1d"]["note"]), ("firm", "", ""))
        self.assertEqual(n["0x02"]["assumed"], "weak")
        tree_lab.save(0x1D, {"verdict": "newmode", "note": "it cycles"})
        self.assertEqual(tree_lab.notes()["0x1d"]["assumed"], "")

    def test_faint_flash_is_read_as_heard_no_effect(self):
        os.makedirs(os.path.dirname(tree_lab.NOTES))
        with open(tree_lab.NOTES, "w") as f:
            json.dump({"codes": {"0x60": {"verdict": "faint flash", "note": ""}, "0x61": {"verdict": "faint", "note": ""}}}, f)
        n = tree_lab.notes()
        self.assertEqual((n["0x60"]["verdict"], n["0x61"]["verdict"]), ("faint", "faint"))
        self.assertEqual(tree_lab.VERDICTS["faint"], "heard, no effect")
        self.assertEqual(tree_lab.save(0x62, {"verdict": "faint flash"}), (True, "Saved 0x62."))
        self.assertEqual(tree_lab.load()["0x62"]["verdict"], "faint")

    def test_backfill_from_the_app_log_counts_only_accepted_raw_sends(self):
        import datetime
        os.makedirs(os.path.dirname(tree_lab.APP_LOG))
        lines = [
            '2026-11-27T18:59:08 {"action": "raw", "cmd": "16"} -> 400 code must be 00-FF',
            '2026-11-27T18:59:20 {"action": "raw", "code": "16"} -> 200 sent 0x16 (arg FF, param 08)',
            '2026-11-27T19:01:58 {"action": "raw", "arg": "ff", "code": 30, "param": "08"} -> 200 sent 0x1E',
            '2026-11-27T19:02:09 {"action": "mode", "name": "steady-ww"} -> 200 sent steady-ww',
            '2026-11-27T19:02:10 {"action": "lab-note", "code": 30, "verdict": "faint"} -> 200 Saved 0x1e.',
            '2026-11-27T19:03:00 {"action": "raw", "code": 30} -> 409 Not sent: busy',
            '2026-11-27T20:27:40 {"action": "raw", "code": 30, "style": "phone"} -> 200 sent raw 0x1E (phone style, A e3).',
            '2026-11-27T20:28:00 serving on 127.0.0.1:8772',
            'garbage',
        ]
        with open(tree_lab.APP_LOG, "w") as f:
            f.write("\n".join(lines) + "\n")
        self.assertEqual(tree_lab.presses(), {"0x16": {"n": 1, "last": "2026-11-27T18:59:20"}, "0x1e": {"n": 2, "last": "2026-11-27T20:27:40"}})
        self.assertFalse(os.path.exists(tree_lab.NOTES))        # reading does not write
        self.press(0x1E, now=datetime.datetime(2026, 11, 27, 21, 0, 0))
        self.assertEqual(tree_lab.presses()["0x1e"]["n"], 3)
        self.press(0x1E)
        self.assertEqual(tree_lab.presses()["0x1e"]["n"], 4)       # the backfill happened once, not on every press
        self.assertEqual(tree_lab.presses()["0x16"]["n"], 1)

    def test_a_raw_send_counts_but_a_failed_one_and_a_mode_do_not(self):
        self.assertEqual(tree_core.act({"action": "raw", "code": 0x70})[0], 200)
        self.assertEqual(tree_core.act({"action": "raw", "code": 0x70})[0], 200)
        tree_core.act({"action": "mode", "name": "steady-ww"})
        tree.RUNNER = lambda cmd: (self.calls.append(cmd), (1, "no adapter"))[1]
        self.assertNotEqual(tree_core.act({"action": "raw", "code": 0x71})[0], 200)
        p = tree_lab.presses()
        self.assertEqual(p["0x70"]["n"], 2)
        self.assertNotIn("0x71", p)
        self.assertNotIn("0x16", p)

    def test_export_order_and_compact_assumed_line(self):
        self.press(0x2C, 3)
        self.press(0x2D, 1)
        self.press(0x80, 2)
        tree_lab.save(0x90, {"verdict": "newmode", "note": "my find"})
        text = tree_lab.export_text()
        order = [text.index(x) for x in ("Your own notes", "0x90", "App buttons", "Steady warm white", "Heard, no effect, assumed", "2c x3", "Untested")]
        self.assertEqual(order, sorted(order))
        self.assertIn("2c x3, 2d x1?, 80 x2", text)
        untested = text.split("Untested (")[1]
        self.assertIn("0x2e-0x7f", untested)
        self.assertNotIn("0x2c", untested)
        self.assertNotIn("0x80", untested)

    def test_assumed_codes_are_not_untested_but_are_listed(self):
        self.press(0x40)
        n = tree_lab.notes()
        untested = [k for k, e in n.items() if not e["verdict"] and not e["assumed"]]
        self.assertNotIn("0x40", untested)
        self.assertIn("0x41", untested)
        self.assertIn("0x40", tree_lab.interesting())


class CodecTest(unittest.TestCase):
    def test_selftest_against_captured_packets(self):
        ledup_codec.selftest()

    def test_any_command_number_round_trips(self):
        for cmd in (0x00, 0x1D, 0x2C, 0xFF):
            d = ledup_codec.decode(ledup_codec.encode(cmd, arg=0x05, counter=0x77, param=0x09, B=0x77))
            self.assertTrue(d["crc_ok"] and d["prefix_ok"])
            self.assertEqual((d["command"], d["arg"], d["param"], d["A"], d["B"]), (cmd, 5, 9, 0x77, 0x77))


class RawSendTest(Base):
    def test_raw_builds_the_packet_and_sends_it(self):
        tree.RANDINT = lambda a, b: 0x55
        rc = tree.main(["raw", "1d"], out=lambda s: None)
        self.assertEqual(rc, 0)
        d = ledup_codec.decode(self.adverts()[0])
        self.assertEqual((d["command"], d["arg"], d["param"], d["A"], d["B"], d["crc_ok"]), (0x1D, 0xFF, 0x08, 0x55, 0x55, True))
        self.assertEqual([c[3] for c in self.calls], ["add-adv", "rm-adv"])

    def test_arg_and_param_options(self):
        tree.main(["raw", "0xA0", "--arg", "05", "--param", "ff"], out=lambda s: None)
        d = ledup_codec.decode(self.adverts()[0])
        self.assertEqual((d["command"], d["arg"], d["param"]), (0xA0, 5, 0xFF))

    def test_counter_is_in_range_and_never_repeats_the_previous(self):
        seq = iter([0x30, 0x30, 0x30, 0x31])
        tree.RANDINT = lambda a, b: next(seq)
        self.assertEqual(tree.fresh_counter(None), 0x30)
        self.assertEqual(tree.fresh_counter(0x30), 0x31)
        tree.RANDINT = self._saved[6]
        for _ in range(300):
            c = tree.fresh_counter(0x77)
            self.assertTrue(0x20 <= c <= 0xEF and c != 0x77)

    def test_repeated_sends_use_different_counters(self):
        for _ in range(8):
            tree.main(["raw", "1d"], out=lambda s: None)
        counters = [ledup_codec.decode(a)["A"] for a in self.adverts()]
        self.assertTrue(all(x != y for x, y in zip(counters, counters[1:])))
        self.assertEqual(tree.load_state()["raw_counter"], counters[-1])

    def test_raw_leaves_the_variant_counter_and_records_last(self):
        tree.main(["raw", "1d"], out=lambda s: None)
        st = tree.load_state()
        self.assertNotIn("variant", st)
        self.assertEqual(st["last"]["code"], "raw 0x1D")

    def test_bad_hex_sends_nothing(self):
        for argv in (["raw", "zz"], ["raw", "100"], ["raw", "10", "--arg", "1ff"], ["raw", "10", "--param", "q"]):
            self.assertEqual(tree.main(argv, out=lambda s: None), 2)
        self.assertEqual(self.calls, [])

    def test_kill_switch_dry_run_and_cleanup(self):
        os.makedirs(os.path.dirname(tree.DISABLED))
        open(tree.DISABLED, "w").close()
        self.assertEqual(tree.main(["raw", "1d"], out=lambda s: None), 3)
        self.assertEqual(self.calls, [])
        os.remove(tree.DISABLED)
        lines = []
        self.assertEqual(tree.main(["--dry-run", "raw", "1d"], out=lines.append), 0)
        self.assertEqual(self.calls, [])
        self.assertTrue(any("add-adv" in l for l in lines))
        tree.RUNNER = lambda cmd: (self.calls.append(cmd), (1, "no adapter") if "add-adv" in cmd else (0, ""))[1]
        self.assertEqual(tree.main(["raw", "1d"], out=lambda s: None), 1)
        self.assertEqual(self.calls[-1][3], "rm-adv")

    def test_busy_lock_is_refused(self):
        with tree.lock_held():
            self.assertEqual(tree.main(["raw", "1d"], out=lambda s: None), 4)
        self.assertEqual(self.calls, [])


class NotesTest(Base):
    def test_prefill_covers_the_app_buttons(self):
        n = tree_lab.notes()
        self.assertEqual(len(n), 256)
        self.assertIn("power", n["0x10"]["note"])
        for code, name in ((0x16, "Steady warm white"), (0x13, "Steady multicolor"), (0x0C, "Twinkle warm white"), (0x19, "Slow fade warm white"),
                           (0x14, "Slow fade multicolor"), (0x0A, "Slow color variable"), (0x18, "Fast flip"), (0x06, "Slow flip"),
                           (0x07, "Slow fade colors"), (0xAA, "Demo"), (0x11, "Dimmer"), (0x0E, "Timer")):
            self.assertIn("app button: %s (heard from one iPhone" % name, n["0x%02x" % code]["note"], code)
        self.assertIn("faint flash", n["0x11"]["note"])
        self.assertEqual(n["0x11"]["verdict"], "faint")
        self.assertEqual(n["0x20"]["b"], "01")
        self.assertEqual((n["0x20"]["verdict"], n["0x20"]["note"]), ("", ""))
        self.assertTrue(n["0x11"]["prefilled"] and not n["0x34"]["prefilled"])
        self.assertFalse(os.path.exists(tree_lab.NOTES))

    def test_save_overrides_prefill_and_persists(self):
        ok, _ = tree_lab.save(0x1D, {"verdict": "bright", "note": "it was bright", "arg": "05", "param": "09"})
        self.assertTrue(ok)
        e = tree_lab.notes()["0x1d"]
        self.assertEqual((e["verdict"], e["note"], e["arg"], e["param"], e["prefilled"]), ("bright", "it was bright", "05", "09", False))
        self.assertEqual(tree_lab.notes()["0x16"]["verdict"], "same")
        self.assertIn("0x1d", json.load(open(tree_lab.NOTES))["codes"])

    def test_a_saved_note_replaces_the_prefill(self):
        tree_lab.save(0x16, {"verdict": "newmode", "note": "mine"})
        n = tree_lab.notes()
        self.assertEqual((n["0x16"]["note"], n["0x16"]["prefilled"]), ("mine", False))

    def test_b_field_is_saved_and_checked(self):
        self.assertTrue(tree_lab.save(0x11, {"verdict": "faint", "note": "x", "b": "36"})[0])
        self.assertEqual(tree_lab.notes()["0x11"]["b"], "36")
        self.assertFalse(tree_lab.save(0x11, {"b": "1ff"})[0])
        self.assertEqual(tree_lab.notes()["0x12"]["b"], "01")

    def test_save_can_clear_a_prefilled_verdict(self):
        tree_lab.save("0x0d", {"verdict": "", "note": ""})
        self.assertNotIn("0x0d", tree_lab.interesting())

    def test_save_refuses_bad_input(self):
        for code, f in ((300, {}), ("zz", {}), (1, {"verdict": "wow"}), (1, {"note": "x" * 1001}), (1, {"arg": "1ff"}), (1, {"param": "g"})):
            self.assertFalse(tree_lab.save(code, f)[0], (code, f))
        self.assertFalse(os.path.exists(tree_lab.NOTES))

    def test_export_text(self):
        tree_lab.save(0x40, {"verdict": "faint", "note": "blip", "arg": "05"})
        text = tree_lab.export_text()
        self.assertIn("0x40", text)
        self.assertIn("[arg 05, param 08, B 01]", text)
        self.assertIn("App buttons (13)", text)
        self.assertIn("Untested (242): 0x00-0x05, 0x08-0x09, 0x0b, 0x0d", text)


class ActTest(Base):
    def test_raw_action(self):
        code, out = tree_core.act({"action": "raw", "code": 0x1D, "arg": "05", "param": "09"})
        self.assertEqual((code, out["ok"], out["message"]), (200, True, "sent 0x1D (arg 05, param 09)"))
        d = ledup_codec.decode(self.adverts()[0])
        self.assertEqual((d["command"], d["arg"], d["param"]), (0x1D, 5, 9))

    def test_raw_action_refuses_bad_code_and_stub_sender_untouched(self):
        self.assertEqual(tree_core.act({"action": "raw", "code": 256})[0], 400)
        self.assertEqual(tree_core.act({"action": "raw", "code": "zz"})[0], 400)
        self.assertEqual(self.calls, [])

    def test_lab_note_action(self):
        code, out = tree_core.act({"action": "lab-note", "code": 0x41, "verdict": "unsure", "note": "hm"})
        self.assertEqual((code, out["ok"]), (200, True))
        self.assertEqual(tree_core.act({"action": "lab-note", "code": 0x41, "verdict": "bogus"})[0], 400)
        self.assertEqual(self.calls, [])


class PhoneStyleTest(Base):
    STYLE = "phone"

    def test_raw_action_default_is_phone_style_with_a_and_b(self):
        tree.save_state({"a_counter": 0x40})
        code, out = tree_core.act({"action": "raw", "code": 0x11, "b": "36"})
        self.assertEqual((code, out["ok"]), (200, True))
        d = ledup_codec.decode(self.adverts()[0])
        self.assertEqual((d["command"], d["ident"], d["A"], d["B"]), (0x11, "000000", 0x41, 0x36))

    def test_style_switch_in_the_action(self):
        tree_core.act({"action": "raw", "code": 0x1D, "style": "published"})
        self.assertEqual(ledup_codec.decode(self.adverts()[0])["ident"], "ffffff")
        tree_core.act({"action": "mode", "name": "fast-flip", "style": "phone"})
        d = ledup_codec.decode(self.adverts()[1])
        self.assertEqual((d["ident"], d["command"]), ("000000", 0x18))
        self.assertEqual(tree_core.act({"action": "power", "style": "wild"})[0], 400)
        self.assertEqual(len(self.adverts()), 2)

    def test_lab_save_then_send_uses_the_saved_b(self):
        tree_core.act({"action": "lab-note", "code": 0x11, "verdict": "faint", "b": "24"})
        e = tree_lab.notes()["0x11"]
        tree_core.act({"action": "raw", "code": 0x11, "arg": e["arg"], "param": e["param"], "b": e["b"]})
        self.assertEqual(ledup_codec.decode(self.adverts()[0])["B"], 0x24)


class IosCodecTest(unittest.TestCase):
    """The twelve packets an iPhone sent (decoded plaintext), as synthetic fixtures."""
    PLAIN = ["a21f5a08005a0000003708aaff0188dd", "a21f5a08005a000000380811ff36ac51", "a21f5a08005a00000039080eff0186d0",
             "a21f5a08005a0000003a0816ff011d8e", "a21f5a08005a0000003b0813ff01e4bc", "a21f5a08005a0000003c080cff016a43",
             "a21f5a08005a0000003d0819ff0106f4", "a21f5a08005a0000003e0814ff01b516", "a21f5a08005a0000003f080aff017f88",
             "a21f5a08005a000000400818ff015dc7", "a21f5a08005a000000410806ff019759", "a21f5a08005a000000420807ff01871e"]
    CMDS = [0xAA, 0x11, 0x0E, 0x16, 0x13, 0x0C, 0x19, 0x14, 0x0A, 0x18, 0x06, 0x07]

    def test_phone_form_round_trips_all_twelve(self):
        for i, (plain, cmd) in enumerate(zip(self.PLAIN, self.CMDS)):
            a, b = 0x37 + i, 0x36 if cmd == 0x11 else 1
            adv = ledup_codec.encode_ios(cmd, a, b)
            self.assertTrue(adv.startswith("02011a1b03") and adv.endswith("10111213141516171819"))
            self.assertEqual(len(adv), 62)
            d = ledup_codec.decode_ios(adv)
            self.assertEqual(d["plain_hex"], plain)
            self.assertTrue(d["crc_ok"] and d["prefix_ok"])
            self.assertEqual((d["command"], d["A"], d["B"], d["ident"], d["arg"], d["param"]), (cmd, a, b, "000000", 0xFF, 8))

    def test_phone_form_whitening_differs_from_android_and_both_decode_the_same_plaintext(self):
        a = ledup_codec.encode(0x16, counter=0x3A, B=1, ident=ledup_codec.IDENT_PHONE)
        i = ledup_codec.encode_ios(0x16, 0x3A, 1)
        self.assertNotEqual(a[8:40], i[10:42])
        self.assertEqual(ledup_codec.decode(a)["plain_hex"], ledup_codec.decode_ios(i)["plain_hex"])

    def test_a_bad_crc_is_flagged(self):
        adv = bytearray(bytes.fromhex(ledup_codec.encode_ios(0x16, 1)))
        adv[8] ^= 0x40
        self.assertFalse(ledup_codec.decode_ios(adv.hex())["crc_ok"])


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

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Content-Type": "application/json", "X-Tree": "1"} if body is not None else {}
        c.request(method, path, body=None if body is None else json.dumps(body).encode(), headers=h)
        r = c.getresponse()
        out = (r.status, r.read())
        c.close()
        return out

    def test_lab_page_and_link(self):
        st, body = self.req("GET", "/lab")
        page = body.decode()
        self.assertEqual(st, 200)
        for needle in ("max(50px", "Steady warm white", "Power", "/api/lab", "sh_reset", "sh_arg", "sh_b", "Untested", "Did more than flash", "A faint flash only means the tree heard the packet", "heard, no effect",
                       "phone style", "published style", "Listen 60 s"):
            self.assertIn(needle, page)
        self.assertIn('href=/lab', self.req("GET", "/")[1].decode())
        self.assertIn('href=/>Back', page)

    def test_notes_api_round_trip_and_export(self):
        st, body = self.req("GET", "/api/lab")
        self.assertEqual((st, len(json.loads(body)["codes"])), (200, 256))
        st, body = self.req("POST", "/api/do", {"action": "lab-note", "code": 0x50, "verdict": "faint", "note": "blip"})
        self.assertEqual((st, json.loads(body)["ok"]), (200, True))
        self.assertEqual(json.loads(self.req("GET", "/api/lab")[1])["codes"]["0x50"]["note"], "blip")
        self.assertEqual(json.loads(self.req("GET", "/lab/notes.json")[1])["0x50"]["verdict"], "faint")
        self.assertIn("blip", self.req("GET", "/lab/notes.txt")[1].decode())
        self.assertEqual(self.calls, [])

    def test_raw_post_sends_once_with_stub(self):
        st, body = self.req("POST", "/api/do", {"action": "raw", "code": 0x1D})
        self.assertEqual((st, json.loads(body)["ok"]), (200, True))
        self.assertEqual(len(self.adverts()), 1)


if __name__ == "__main__":
    unittest.main()
