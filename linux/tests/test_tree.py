#!/usr/bin/env python3
"""Tests for the Christmas tree remote (bin/tree.py). The runner and the sleep are stubbed: nothing here
touches Bluetooth or sudo, and state lives in a temp folder.

Run: python3 tests/test_tree.py   (from the linux/ folder; standard library only)
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "bin"))
import ledup_codec  # noqa: E402
import tree  # noqa: E402

SET = tree.load_settings()


class Base(unittest.TestCase):
    STYLE = "published"      # the old tests are about the published packets; TestPhoneStyle below covers the default
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._real_settings = SET
        self._settings_path = tree.SETTINGS
        self._saved = (tree.STATE, tree.LOCK, tree.DISABLED, tree.LOG, tree.RUNNER, tree.SLEEP)
        tree.STATE = os.path.join(self.tmp, "state", "tree.json")
        tree.LOCK = os.path.join(self.tmp, "state", "tree.lock")
        tree.DISABLED = os.path.join(self.tmp, "state", "DISABLED")
        tree.LOG = os.path.join(self.tmp, "logs", "tree.log")
        self.calls = []
        self.sleeps = []
        self.fail_add = False
        tree.RUNNER = self.runner
        tree.SLEEP = self.sleeps.append
        self.use_style(self.STYLE)

    def tearDown(self):
        tree.SETTINGS = self._settings_path
        tree.STATE, tree.LOCK, tree.DISABLED, tree.LOG, tree.RUNNER, tree.SLEEP = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def use_style(self, style):
        """Point tree.py at a temp copy of settings/tree.json with this send style (the real file's default is phone)."""
        path = os.path.join(self.tmp, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(self._real_settings, style=style), f)
        tree.SETTINGS = path

    def runner(self, cmd):
        self.calls.append(cmd)
        if self.fail_add and "add-adv" in cmd:
            return 1, "Add advertising failed"
        return 0, ""

    def cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = tree.main(list(argv), out=lambda s: print(s))
        return rc, buf.getvalue()

    def verbs(self):
        return [c[c.index("btmgmt") + 1] for c in self.calls]


class TestSettings(unittest.TestCase):
    def test_table_shape(self):
        self.assertTrue(SET["source"])
        self.assertEqual(len(SET["power"]), 6)
        self.assertEqual(sorted(SET["modes"]), ["slow-fade-mlt", "slow-fade-ww", "steady-mlt", "steady-ww", "twinkle-ww"])
        self.assertEqual(SET["style"], "phone")
        for table in [SET["power"]] + list(SET["modes"].values()):
            self.assertEqual(len(table), 6)
            for h in table:
                self.assertEqual(len(h), 40)
                bytes.fromhex(h)
                self.assertTrue(h.startswith("13fff0ff"))   # length 0x13, manufacturer data, 0xFFF0: no flag bytes
        self.assertEqual(SET["instance"], 1)


class TestSend(Base):
    def test_power_sends_add_hold_remove(self):
        rc, text = self.cli("power")
        self.assertEqual(rc, 0)
        self.assertEqual(self.verbs(), ["add-adv", "rm-adv"])
        add, rm = self.calls
        self.assertEqual(add[-4:], ["-g", "-d", SET["power"][0], "1"])
        self.assertEqual(rm[-2:], ["rm-adv", "1"])
        self.assertEqual(self.sleeps, [3])
        self.assertIn("guess", text)

    def test_variants_cycle_across_commands(self):
        used = []
        for _ in range(7):
            self.calls.clear()
            self.assertEqual(self.cli("power")[0], 0)
            used.append(self.calls[0][-2])
        self.assertEqual(used[:6], SET["power"])
        self.assertEqual(used[6], SET["power"][0])   # wraps
        self.assertEqual(len(set(used[:6])), 6)

    def test_counter_is_shared_so_a_mode_never_repeats_the_last_variant(self):
        self.cli("power")
        self.calls.clear()
        self.cli("mode", "twinkle-ww")
        self.assertEqual(self.calls[0][-2], SET["modes"]["twinkle-ww"][1])

    def test_unknown_mode(self):
        rc, text = self.cli("mode", "disco")
        self.assertEqual(rc, 2)
        self.assertEqual(self.calls, [])
        self.assertIn("steady-ww", text)

    def test_every_mode_sends_its_row(self):
        for name, rows in SET["modes"].items():
            self.calls.clear()
            tree.save_state({"variant": 2})
            self.assertEqual(self.cli("mode", name)[0], 0)
            self.assertEqual(self.calls[0][-2], rows[2])


class TestCommandsTable(unittest.TestCase):
    def test_twelve_buttons_plus_power_as_the_app_sends_them(self):
        c = SET["commands"]
        self.assertEqual(c["power"]["cmd"], "10")
        want = {"steady-ww": "16", "steady-mlt": "13", "twinkle-ww": "0c", "slow-fade-ww": "19", "slow-fade-mlt": "14",
                "slow-color-variable": "0a", "fast-flip": "18", "slow-flip": "06", "slow-fade-colors": "07",
                "demo": "aa", "dimmer": "11", "timer": "0e"}
        self.assertEqual({k: v["cmd"] for k, v in c.items() if k != "power"}, want)
        groups = {}
        for k, v in c.items():
            groups.setdefault(v["group"], []).append(k)
        self.assertEqual(groups["main"], ["steady-ww", "steady-mlt", "twinkle-ww", "slow-fade-ww", "slow-fade-mlt"])
        self.assertEqual(groups["color"], ["slow-color-variable", "fast-flip", "slow-flip", "slow-fade-colors"])
        self.assertEqual(groups["extras"], ["demo", "dimmer", "timer"])
        self.assertEqual(sorted(k for k, v in c.items() if v.get("unconfirmed")), [])
        self.assertIn("faint flash", c["dimmer"]["hint"])
        self.assertIn("hours are not mapped", c["timer"]["hint"])
        for k, v in c.items():
            self.assertTrue(v["label"])
            self.assertEqual(len(v["cmd"]), 2)


class TestPhoneStyle(Base):
    STYLE = "phone"

    def decoded(self, i=-1):
        adds = [c for c in self.calls if "add-adv" in c]
        return ledup_codec.decode(adds[i][adds[i].index("-d") + 1])

    def test_default_style_is_phone_and_plaintext_matches_the_capture(self):
        tree.RANDINT = lambda a, b: 0x37
        self.assertEqual(self.cli("mode", "demo")[0], 0)
        d = self.decoded()
        self.assertEqual(d["plain_hex"], "a21f5a08005a0000003708aaff0188dd")     # the iPhone's Demo press, first packet of the capture
        self.assertEqual((d["ident"], d["A"], d["B"], d["command"], d["arg"], d["param"]), ("000000", 0x37, 1, 0xAA, 0xFF, 8))

    def test_a_counter_goes_up_by_one_per_send_and_persists(self):
        tree.RANDINT = lambda a, b: 0x40
        for name in ("steady-ww", "fast-flip", "timer"):
            self.assertEqual(self.cli("mode", name)[0], 0)
        self.assertEqual([self.decoded(i)["A"] for i in range(3)], [0x40, 0x41, 0x42])
        self.assertEqual(tree.load_state()["a_counter"], 0x42)
        self.assertNotIn("variant", tree.load_state())

    def test_a_wraps_at_ff(self):
        tree.save_state({"a_counter": 0xFE})
        self.cli("mode", "steady-ww")
        self.cli("mode", "steady-ww")
        self.assertEqual([self.decoded(0)["A"], self.decoded(1)["A"]], [0xFF, 0x00])

    def test_power_is_command_10_built_the_same_way_and_toggles_the_guess(self):
        tree.save_state({"a_counter": 0x10})
        rc, text = self.cli("power")
        self.assertEqual(rc, 0)
        d = self.decoded()
        self.assertEqual((d["command"], d["A"], d["B"], d["ident"]), (0x10, 0x11, 1, "000000"))
        self.assertEqual(tree.load_state()["power"], "on")
        self.assertIn("guess", text)

    def test_every_command_goes_out_with_its_byte(self):
        for name, meta in SET["commands"].items():
            if name == "power":
                continue
            self.calls.clear()
            self.assertEqual(self.cli("mode", name)[0], 0)
            self.assertEqual(self.decoded()["command"], int(meta["cmd"], 16), name)
            self.assertEqual(tree.load_state()["last"]["code"], name)

    def test_raw_phone_style_with_a_b_field(self):
        tree.save_state({"a_counter": 0x20})
        self.assertEqual(self.cli("raw", "11", "--b", "36")[0], 0)
        d = self.decoded()
        self.assertEqual((d["command"], d["B"], d["A"], d["ident"]), (0x11, 0x36, 0x21, "000000"))
        self.assertEqual(self.cli("raw", "18")[0], 0)
        self.assertEqual(self.decoded()["B"], 1)
        self.assertEqual(tree.load_state()["last"]["code"], "raw 0x18")

    def test_style_option_overrides_the_setting(self):
        self.assertEqual(self.cli("--style", "published", "power")[0], 0)
        self.assertEqual(self.calls[0][-2], SET["power"][0])
        self.calls.clear()
        self.use_style("published")
        self.assertEqual(self.cli("--style", "phone", "power")[0], 0)
        self.assertEqual(self.decoded()["ident"], "000000")

    def test_published_style_sends_a_published_raw_packet_for_a_command_with_no_table(self):
        self.use_style("published")
        self.assertEqual(self.cli("mode", "fast-flip")[0], 0)
        d = self.decoded()
        self.assertEqual((d["command"], d["ident"]), (0x18, "ffffff"))
        self.assertEqual(tree.load_state()["last"]["code"], "fast-flip")

    def test_dry_run_changes_nothing_and_kill_switch_stops_it(self):
        rc, text = self.cli("--dry-run", "mode", "dimmer")
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(tree.STATE))
        self.assertIn("add-adv", text)
        os.makedirs(os.path.dirname(tree.DISABLED), exist_ok=True)
        open(tree.DISABLED, "w").close()
        self.assertEqual(self.cli("mode", "dimmer")[0], 3)
        self.assertEqual(self.calls, [])

    def test_failed_add_keeps_a_counter_and_still_removes(self):
        tree.save_state({"a_counter": 0x30})
        self.fail_add = True
        self.assertEqual(self.cli("mode", "demo")[0], 1)
        self.assertEqual(tree.load_state()["a_counter"], 0x30)
        self.assertEqual(self.verbs()[-1], "rm-adv")

    def test_second_sender_is_refused(self):
        with tree.lock_held():
            self.assertEqual(self.cli("mode", "demo")[0], 4)
        self.assertEqual(self.calls, [])

    def test_unknown_mode_lists_the_commands(self):
        rc, text = self.cli("mode", "disco")
        self.assertEqual(rc, 2)
        self.assertIn("fast-flip", text)


class TestState(Base):
    def test_power_toggles_the_guess(self):
        self.cli("power")
        self.assertEqual(tree.load_state()["power"], "on")
        self.cli("power")
        self.assertEqual(tree.load_state()["power"], "off")

    def test_on_off_use_the_guess(self):
        rc, text = self.cli("on")
        self.assertEqual((rc, tree.load_state()["power"]), (0, "on"))
        self.calls.clear()
        rc, text = self.cli("on")   # already on by the guess: nothing sent
        self.assertEqual(self.calls, [])
        self.assertIn("guess", text)
        self.cli("--force", "on")
        self.assertEqual(self.verbs(), ["add-adv", "rm-adv"])
        self.calls.clear()
        self.cli("off")
        self.assertEqual(tree.load_state()["power"], "off")
        self.assertEqual(self.verbs(), ["add-adv", "rm-adv"])

    def test_set_state_sends_nothing(self):
        self.cli("set-state", "on")
        self.assertEqual(self.calls, [])
        self.assertEqual(tree.load_state()["power"], "on")
        self.cli("set-state", "unknown")
        self.assertNotIn("power", tree.load_state())

    def test_list_reports_guess(self):
        rc, text = self.cli("list")
        self.assertEqual(rc, 0)
        self.assertIn("steady-ww", text)
        self.assertIn("guess", text)
        self.assertEqual(self.calls, [])


class TestDryRun(Base):
    def test_prints_commands_and_changes_nothing(self):
        rc, text = self.cli("--dry-run", "power")
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sleeps, [])
        self.assertIn("btmgmt add-adv -g -d " + SET["power"][0] + " 1", text)
        self.assertIn("btmgmt rm-adv 1", text)
        self.assertFalse(os.path.exists(tree.STATE))   # variant not advanced, state not written

    def test_dry_run_on_does_not_record(self):
        self.cli("--dry-run", "on")
        self.assertFalse(os.path.exists(tree.STATE))


class TestLock(Base):
    def test_second_sender_is_refused(self):
        with tree.lock_held():
            rc, text = self.cli("power")
        self.assertEqual(rc, 4)
        self.assertEqual(self.calls, [])
        self.assertIn("another", text)
        self.assertEqual(self.cli("power")[0], 0)   # free again afterwards

    def test_lock_released_after_error(self):
        self.fail_add = True
        self.cli("power")
        self.fail_add = False
        self.assertEqual(self.cli("power")[0], 0)


class TestCleanup(Base):
    def test_failed_add_still_removes_and_keeps_state(self):
        self.fail_add = True
        rc, text = self.cli("power")
        self.assertEqual(rc, 1)
        self.assertEqual(self.verbs(), ["add-adv", "rm-adv"])
        self.assertIn("le on", text)
        self.assertFalse(os.path.exists(tree.STATE))   # nothing was sent, so no variant used, no guess changed

    def test_error_during_hold_still_removes(self):
        def boom(_):
            raise KeyboardInterrupt()
        tree.SLEEP = boom
        with self.assertRaises(KeyboardInterrupt):
            self.cli("power")
        self.assertEqual(self.verbs(), ["add-adv", "rm-adv"])
        self.assertFalse(os.path.exists(tree.STATE))


class TestKillSwitch(Base):
    def test_disabled_sends_nothing(self):
        os.makedirs(os.path.dirname(tree.DISABLED))
        open(tree.DISABLED, "w").close()
        for argv in (["power"], ["on"], ["mode", "steady-ww"], ["--dry-run", "power"]):
            rc, text = self.cli(*argv)
            self.assertEqual(rc, 3, argv)
            self.assertIn("kill switch", text)
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(tree.STATE))


if __name__ == "__main__":
    unittest.main()
