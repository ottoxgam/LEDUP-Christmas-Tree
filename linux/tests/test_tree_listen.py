#!/usr/bin/env python3
"""Tests for tree_listen (hear the stock app and decode its presses). Bluetooth is stubbed: btmon's log is
synthetic text built from the twelve packets an iPhone sent (never the raw capture), the hcitool runner and the sleep are replaced, and
state lives in a temp folder. Nothing is scanned.

Run: python3 tests/test_tree_listen.py   (from the linux/ folder; standard library only)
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
import ledup_codec  # noqa: E402
import tree  # noqa: E402
import tree_app  # noqa: E402
import tree_core  # noqa: E402
import tree_listen  # noqa: E402

BUTTONS = [(0xAA, 1), (0x11, 0x36), (0x0E, 1), (0x16, 1), (0x13, 1), (0x0C, 1), (0x19, 1), (0x14, 1), (0x0A, 1), (0x18, 1), (0x06, 1), (0x07, 1)]


def hexdump(data):
    lines = []
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        lines.append("        %-48s  %s" % (" ".join("%02x" % b for b in chunk), "." * len(chunk)))
    return "\n".join(lines)


def event(t, adv, n=1):
    """One btmon LE Extended Advertising Report block (laid out as the real log lays it out) carrying `adv` bytes."""
    return ("> HCI Event: LE Meta Event (0x3e) plen 57                #%d [hci0] %.6f\n      LE Extended Advertising Report (0x0d)\n"
            "        Num reports: 1\n          Address: 7A:44:D9:A9:73:AA (Resolvable)\n          RSSI: -70 dBm (0xba)\n"
            "          Data length: 0x%02x\n%s\n        Flags: 0x1a\n" % (n, t, len(adv), hexdump(adv)))


def phone_log(presses=BUTTONS, repeats=3, start=30.0):
    text = "< HCI Command: LE Set Extended Scan Enable (0x08|0x0042) plen 6   #1 [hci0] 1.0\n          Data: 421f520001\n"
    for i, (cmd, b) in enumerate(presses):
        adv = bytes.fromhex(ledup_codec.encode_ios(cmd, 0x37 + i, b))
        for r in range(repeats):
            text += event(start + i * 2.5 + r * 0.1, adv, i * repeats + r)
    return text


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._saved = (tree.LOCK, tree.RUNNER, tree.SLEEP, tree_listen.BTMON, tree_listen.RUNNER, tree_listen.SLEEP, tree_listen.STATE_DIR, tree_app.log)
        tree.LOCK = os.path.join(self.tmp, "state", "tree.lock")
        tree_listen.STATE_DIR = os.path.join(self.tmp, "state")
        tree_app.log = lambda text: None
        self.log_text = phone_log()
        self.calls, self.sleeps, self.logs = [], [], []
        self.fail_on = None
        tree_listen.BTMON = self.btmon
        tree_listen.RUNNER = self.runner
        tree_listen.SLEEP = self.sleeps.append

        def no_send(cmd):
            raise AssertionError("tree.py must not send: %r" % (cmd,))
        tree.RUNNER = no_send

    def tearDown(self):
        (tree.LOCK, tree.RUNNER, tree.SLEEP, tree_listen.BTMON, tree_listen.RUNNER, tree_listen.SLEEP, tree_listen.STATE_DIR, tree_app.log) = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def btmon(self, path, seconds):
        self.calls.append(["btmon", int(seconds)])
        self.logs.append(path)
        with open(path, "w") as f:
            f.write(self.log_text)

        class P:
            def wait(self, timeout=None):
                return 0
        return P()

    def runner(self, cmd):
        self.calls.append(cmd)
        if self.fail_on and self.fail_on in cmd:
            return 1, "Can't init device hci0"
        return 0, ""

    def hci(self):
        return [c[c.index("cmd") + 1:] for c in self.calls if c[0] in ("sudo", "hcitool")]


def uuid_event(t, adv, n=1):
    """The same report as btmon prints it when it only shows the parsed form: flags, then the 16-bit service UUID list (no hex dump)."""
    uuids = [adv[i + 1] << 8 | adv[i] for i in range(5, len(adv) - 1, 2)]
    body = "".join("          Unknown (0x%04x)\n" % u for u in uuids)
    return ("> HCI Event: LE Meta Event (0x3e) plen 57                #%d [hci0] %.6f\n      LE Extended Advertising Report (0x0d)\n"
            "        Num reports: 1\n          Event type: Connectable (0x0013)\n          Data length: 0x%02x\n        Flags: 0x1a\n"
            "          LE General Discoverable Mode\n        16-bit Service UUIDs (complete): %d entries\n%s"
            "> HCI Event: Something Else (0x01)  #9 [hci0] %.6f\n          Unknown (0x1234)\n" % (n, t, len(adv), len(uuids), body, t + 0.01))


def ascii_dump(data):
    """A hex dump whose ascii column is the real one: printable bytes shown as themselves (so ':' and hex-looking pairs can appear)."""
    lines = []
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        lines.append("        %-48s  %s" % (" ".join("%02x" % b for b in chunk), "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)))
    return "\n".join(lines)


class LayoutTest(Base):
    def test_hex_lines_ignore_the_ascii_column(self):
        self.assertEqual(tree_listen._bytes_of("        02 01 1a 1b 03 3a 3a 61 62 63 64 65 66 67 68 69  ....::abcdefghi"), [2, 1, 0x1a, 0x1b, 3, 0x3a, 0x3a, 0x61, 0x62, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69])
        self.assertEqual(tree_listen._bytes_of("        a0 12 38 bd 5e 10 11 12 13 14 15 16 17 18 19     ..8.^.......... "), [0xa0, 0x12, 0x38, 0xbd, 0x5e] + list(range(0x10, 0x1a)))
        self.assertEqual(tree_listen._bytes_of("        a0 12  ab"), [0xa0, 0x12])
        self.assertIsNone(tree_listen._bytes_of("          Address: 7A:44:D9:A9:73:AA (Resolvable)"))
        self.assertIsNone(tree_listen._bytes_of("        Flags: 0x1a"))

    def test_a_dump_with_colons_in_the_ascii_is_not_dropped(self):
        adv = bytearray(bytes.fromhex(ledup_codec.encode_ios(0x16, 0x20, 1)))
        text = event(3.0, bytes(adv)).replace(hexdump(bytes(adv)), ascii_dump(bytes(adv)))
        self.assertEqual([r["command"] for r in tree_listen.decode_events(tree_listen.parse(text))], [0x16])
        adv2 = bytes.fromhex(ledup_codec.encode_ios(0x18, 0x21, 1))
        marked = ascii_dump(adv2)
        lines = marked.split("\n")
        lines[0] = lines[0][:58] + ":" + lines[0][59:]      # a colon in the ascii column, as a real byte 0x3a prints
        text = event(4.0, adv2).replace(hexdump(adv2), "\n".join(lines))
        self.assertEqual([r["command"] for r in tree_listen.decode_events(tree_listen.parse(text))], [0x18])

    def test_a_report_in_each_layout_is_decoded(self):
        a1 = bytes.fromhex(ledup_codec.encode_ios(0x16, 0x30, 1))
        a2 = bytes.fromhex(ledup_codec.encode_ios(0x13, 0x31, 1))
        a3 = bytes.fromhex(ledup_codec.encode_ios(0x0C, 0x32, 1))
        text = event(10.0, a1) + uuid_event(12.0, a2) + event(14.0, a3, 5) + uuid_event(14.2, a3, 6) + uuid_event(14.4, a2, 7)
        rows = tree_listen.decode_events(tree_listen.parse(text))
        self.assertEqual([(r["command"], r["A"], r["count"]) for r in rows], [(0x16, 0x30, 1), (0x13, 0x31, 2), (0x0C, 0x32, 2)])
        self.assertEqual([r["t"] for r in rows], [10.0, 12.0, 14.0])

    def test_uuid_lines_of_other_events_are_not_mistaken_for_adverts(self):
        text = event(1.0, bytes.fromhex("0201060909546573742054656d70")) + uuid_event(2.0, bytes.fromhex("0201060909546573742054656d70"))
        self.assertEqual(tree_listen.decode_events(tree_listen.parse(text)), [])


class ParseTest(Base):
    def test_all_twelve_presses_are_decoded_once_each(self):
        rows = tree_listen.decode_events(tree_listen.parse(self.log_text))
        self.assertEqual(len(rows), 12)
        self.assertEqual([r["command"] for r in rows], [c for c, _ in BUTTONS])
        self.assertEqual([r["A"] for r in rows], list(range(0x37, 0x37 + 12)))
        self.assertEqual([r["B"] for r in rows], [b for _, b in BUTTONS])
        self.assertTrue(all(r["count"] == 3 and r["form"] == "phone" and r["ident"] == "000000" for r in rows))
        self.assertEqual(rows[0]["t"], 30.0)

    def test_android_form_is_decoded_too(self):
        adv = bytes.fromhex("020102" + ledup_codec.encode(0x16, counter=0x61, B=1, ident=ledup_codec.IDENT_PHONE))
        rows = tree_listen.decode_events(tree_listen.parse(event(5.0, adv)))
        self.assertEqual([(r["form"], r["command"], r["A"], r["B"]) for r in rows], [("android", 0x16, 0x61, 1)])
        pub = bytes.fromhex("020102" + ledup_codec.encode(0x16, counter=0x61, B=0x61))
        self.assertEqual(tree_listen.decode_events(tree_listen.parse(event(5.0, pub)))[0]["ident"], "ffffff")

    def test_bad_crc_and_foreign_advertisements_are_ignored(self):
        adv = bytearray(bytes.fromhex(ledup_codec.encode_ios(0x16, 1)))
        adv[9] ^= 1
        other = bytes.fromhex("0201060909546573742054656d70")
        text = event(1.0, bytes(adv)) + event(2.0, other)
        self.assertEqual(tree_listen.decode_events(tree_listen.parse(text)), [])

    def test_a_press_repeated_with_a_new_a_is_a_new_packet(self):
        a1 = bytes.fromhex(ledup_codec.encode_ios(0x16, 1))
        a2 = bytes.fromhex(ledup_codec.encode_ios(0x16, 2))
        rows = tree_listen.decode_events(tree_listen.parse(event(1.0, a1) + event(1.1, a1) + event(9.0, a2)))
        self.assertEqual([(r["A"], r["count"]) for r in rows], [(1, 2), (2, 1)])

    def test_present_gives_hex_clock_time_and_button_names(self):
        rows = tree_listen.decode_events(tree_listen.parse(self.log_text))
        out = tree_listen.present(rows, datetime.datetime(2026, 11, 27, 20, 0, 0), tree.load_settings())
        self.assertEqual((out[0]["command"], out[0]["label"], out[0]["time"], out[0]["A"], out[0]["B"]), ("aa", "Demo", "20:00:30", "37", "01"))
        self.assertEqual((out[1]["label"], out[1]["B"], out[1]["time"]), ("Dimmer", "36", "20:00:32"))
        unknown = tree_listen.present([dict(rows[0], command=0xEE)], datetime.datetime(2026, 1, 1), tree.load_settings())
        self.assertEqual(unknown[0]["label"], "")


class ListenTest(Base):
    def test_flow_scan_on_with_duplicates_kept_then_always_off(self):
        rc, rows = tree_listen.listen(60)
        self.assertEqual(rc, 0)
        self.assertEqual(len(rows), 12)
        self.assertEqual(self.calls[0], ["btmon", 60])
        self.assertEqual([h[:2] for h in self.hci()], [["0x08", "0x0042"], ["0x08", "0x0041"], ["0x08", "0x0042"], ["0x08", "0x0042"]])
        self.assertEqual(self.hci()[2][2:4], ["01", "00"])       # enable, filter-duplicates OFF
        self.assertEqual(self.hci()[-1][2:4], ["00", "00"])      # scan off last
        self.assertIn(60, self.sleeps)

    def test_scan_is_switched_off_when_starting_it_fails(self):
        self.fail_on = "0x0041"
        rc, text = tree_listen.listen(30)
        self.assertEqual(rc, 1)
        self.assertIn("could not listen", text)
        self.assertEqual(self.hci()[-1][:4], ["0x08", "0x0042", "00", "00"])
        self.assertNotIn(30, self.sleeps)

    def test_scan_is_switched_off_when_something_breaks_mid_listen(self):
        def boom(s):
            if s == 45:
                raise KeyboardInterrupt
        tree_listen.SLEEP = boom
        with self.assertRaises(KeyboardInterrupt):
            tree_listen.listen(45)
        self.assertEqual(self.hci()[-1][:4], ["0x08", "0x0042", "00", "00"])
        self.assertFalse(os.path.exists(self.logs[0]))

    def test_temp_log_lives_under_state_and_is_removed(self):
        tree_listen.listen(10)
        self.assertEqual(os.path.dirname(self.logs[0]), tree_listen.STATE_DIR)
        self.assertFalse(os.path.exists(self.logs[0]))

    def test_refused_while_a_send_holds_the_lock(self):
        with tree.lock_held():
            rc, text = tree_listen.listen(10)
        self.assertEqual(rc, 4)
        self.assertIn("another tree command", text)
        self.assertEqual(self.calls, [])

    def test_a_send_is_refused_while_listening(self):
        seen = []
        tree_listen.SLEEP = lambda s: seen.append(tree.main(["mode", "demo"], out=lambda t: None)) if s == 20 else None
        tree_listen.listen(20)
        self.assertEqual(seen, [4])

    def test_seconds_are_limited(self):
        tree_listen.listen(9999)
        self.assertEqual(self.calls[0], ["btmon", tree_listen.MAX_SECONDS])
        self.calls.clear()
        tree_listen.listen(0)
        self.assertEqual(self.calls[0], ["btmon", tree_listen.MIN_SECONDS])

    def test_cli_prints_the_list(self):
        lines = []
        self.assertEqual(tree_listen.main(["listen", "60"], out=lines.append), 0)
        self.assertEqual(lines[0], "heard 12 distinct packets")
        self.assertIn("Demo", lines[1])
        self.assertTrue(any("Dimmer" in l and "B 36" in l for l in lines))
        self.assertEqual(tree_listen.main(["listen"], out=lambda t: None), 2)
        self.assertEqual(tree_listen.main(["hear", "5"], out=lambda t: None), 2)


class AppTest(Base):
    def setUp(self):
        super().setUp()
        self.srv = tree_app.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def post(self, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/do", body=json.dumps(body).encode(), headers={"Content-Type": "application/json", "X-Tree": "1"})
        r = c.getresponse()
        out = (r.status, json.loads(r.read()))
        c.close()
        return out

    def test_listen_action_returns_the_presses(self):
        st, out = self.post({"action": "listen", "seconds": 60})
        self.assertEqual((st, out["ok"], len(out["presses"])), (200, True, 12))
        self.assertEqual(out["message"], "Heard 12 button presses.")
        self.assertEqual(out["presses"][1]["label"], "Dimmer")

    def test_listen_action_with_nothing_heard_and_with_a_busy_lock(self):
        self.log_text = ""
        st, out = self.post({"action": "listen"})
        self.assertEqual((st, out["ok"], out["presses"]), (200, True, []))
        self.assertIn("no presses", out["message"])
        with tree.lock_held():
            st, out = self.post({"action": "listen"})
        self.assertEqual((st, out["ok"]), (409, False))

    def test_bad_seconds(self):
        self.assertEqual(tree_core.act({"action": "listen", "seconds": "soon"})[0], 400)

    def test_unreachable_adapter_is_a_502(self):
        self.fail_on = "0x0042"
        st, out = self.post({"action": "listen", "seconds": 5})
        self.assertEqual((st, out["ok"]), (502, False))


if __name__ == "__main__":
    unittest.main()
