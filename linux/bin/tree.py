#!/usr/bin/env python3
"""tree: control a LEDUP Christmas tree from Linux with one-way Bluetooth LE advertisements.

    python3 tree.py [--dry-run] power                  toggle (the tree has one power code)
    python3 tree.py [--dry-run] [--force] on | off     best effort, from the remembered state
    python3 tree.py [--dry-run] mode NAME              any name under `commands` in settings/tree.json (steady-ww, fast-flip, dimmer, ...)
    python3 tree.py [--dry-run] raw HEXCMD [--arg HEX] [--param HEX] [--b HEX]   any command number 00-FF (Lab page)
    add --style phone|published before the verb to override settings "style" (default phone)
    python3 tree.py list                               the modes, the remembered state, the next variant
    python3 tree.py set-state on|off|unknown           correct the remembered guess without sending

The tree reports nothing back, so on/off is only a guess (state/tree.json). A send is `btmgmt add-adv -g -d HEX 1`, held about
3 seconds, then `btmgmt rm-adv 1`, always (also on error). Phone style (the default): the 16-byte plaintext the iPhone app sends
(ident from settings, 00 00 00 by default, an A counter kept in state/tree.json that goes up by one per send, B = 01), over the Android transport. Published style: the 36
packets of settings/tree.json, the next of six variants each time, because the tree ignores a repeat of the last packet it saw. One send at a time (state/tree.lock); state/DISABLED stops all sending. The adapter must already be
powered with LE on (`btmgmt le on`, `btmgmt power on`, as root): this tool never changes that. Packets: settings/tree.json. Standard library
only, Python 3.9-compatible.
"""
import argparse
import datetime
import fcntl
import json
import os
import pty
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledup_codec  # noqa: E402

ROOT = os.path.dirname(HERE)          # the linux/ folder: settings/, state/ and logs/ sit beside bin/
SETTINGS = os.path.join(ROOT, "settings", "tree.json")
STATE = os.path.join(ROOT, "state", "tree.json")
LOCK = os.path.join(ROOT, "state", "tree.lock")
DISABLED = os.path.join(ROOT, "state", "DISABLED")        # kill switch: while this file exists nothing is sent
LOG = os.path.join(ROOT, "logs", "tree.log")
# btmgmt, btmon and hcitool need root. As a normal user this runs them through `sudo -n` (never prompts: it fails instead);
# see the README for a narrow sudoers line, or run the tool as root and no prefix is added.
PRIV = [] if os.geteuid() == 0 else ["sudo", "-n"]
BTMGMT = PRIV + ["btmgmt"]
GUESS_NOTE = "(on/off is a guess: the tree reports nothing back)"


def run_cmd(cmd):
    """The one place that touches Bluetooth: (returncode, output). Tests replace it."""
    # btmgmt hangs with no output when its stdin is not a terminal (a service, the scheduler, </dev/null): give it a pty.
    master, slave = pty.openpty()
    try:
        p = subprocess.run(cmd, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    finally:
        os.close(master)
        os.close(slave)
    return p.returncode, p.stdout.decode("utf-8", "replace")


RUNNER = run_cmd
SLEEP = time.sleep
RANDINT = random.randint
STYLES = ("phone", "published")


class TreeError(Exception):
    pass


def load_settings(path=None):
    with open(path or SETTINGS, encoding="utf-8") as f:
        return json.load(f)


def load_state(path=None):
    try:
        with open(path or STATE, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state, path=None):
    path = path or STATE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), msg))
    except OSError:
        pass


def pick(settings, code, state):
    """(hex, variant index) for `code` ('power' or a mode name) at the state's next variant; one counter for every code."""
    table = settings["power"] if code == "power" else settings["modes"][code]
    idx = int(state.get("variant", 0)) % len(table)
    return table[idx], idx


def style_of(args, settings):
    st = getattr(args, "style", None) or settings.get("style") or "phone"
    return st if st in STYLES else "phone"


def mode_names(settings):
    """The button codes: every key under `commands` except power."""
    return [k for k in settings["commands"] if k != "power"]


def command_byte(settings, code):
    return int(str(settings["commands"][code]["cmd"]), 16)


def next_a(state):
    """The phone app's counter: one more than the last send's, wrapping at 0xff; a random start the first time."""
    prev = state.get("a_counter")
    return RANDINT(0x20, 0xEF) if prev is None else (int(prev) + 1) & 0xFF


def ident_of(settings):
    """The 3 ident bytes for phone style: settings "ident" (hex, e.g. "000000"), default 00 00 00 as one iPhone sent them."""
    raw = str(settings.get("ident") or "000000").replace(" ", "")
    b = bytes.fromhex(raw)
    if len(b) != 3:
        raise ValueError('settings "ident" must be 3 bytes of hex, e.g. "000000"')
    return b


def phone_packet(cmd, a, b=0x01, arg=0xFF, param=0x08, ident=ledup_codec.IDENT_PHONE):
    """The 20-byte hex (Android transport) of the phone app's plaintext: ident (default 00 00 00), counter A, B (01 unless given)."""
    return ledup_codec.encode(cmd, arg=arg, counter=a, param=param, B=b, ident=ident)


def commands(settings, hexstr):
    inst = str(settings.get("instance", 1))
    return [BTMGMT + ["add-adv", "-g", "-d", hexstr, inst], BTMGMT + ["rm-adv", inst]]


def send(settings, hexstr, dry_run=False, out=print):
    """Advertise `hexstr` for hold_seconds, then always remove the instance. Raises TreeError when the add failed."""
    add, rm = commands(settings, hexstr)
    if dry_run:
        out("dry run, nothing sent:")
        out("  " + " ".join(add))
        out("  sleep %s" % settings.get("hold_seconds", 3))
        out("  " + " ".join(rm))
        return
    added = False
    try:
        rc, text = RUNNER(add)
        if rc != 0:
            raise TreeError("btmgmt add-adv failed (rc %s): %s. Is the adapter powered with LE on? (btmgmt le on; btmgmt power on, as root)"
                            % (rc, text.strip()[-300:]))
        added = True
        SLEEP(settings.get("hold_seconds", 3))
    finally:
        rrc, rtext = RUNNER(rm)   # also after a failed add: a half-made instance must not stay
        if rrc != 0 and added:
            log("rm-adv rc %s: %s" % (rrc, rtext.strip()[-200:]))


def fresh_counter(prev):
    """A random counter byte 0x20-0xEF that is never the one used by the previous raw send (the tree ignores a repeat)."""
    while True:
        c = RANDINT(0x20, 0xEF)
        if c != prev:
            return c


def raw_packet(cmd, arg, param, counter, b=None):
    """The published-style 20-byte hex (ident ff ff ff) for any command number: B = counter unless given."""
    return ledup_codec.encode(cmd, arg=arg, counter=counter, param=param, B=counter if b is None else b)


def hexbyte(text):
    v = int(str(text), 16)
    if not 0 <= v <= 0xFF:
        raise ValueError(text)
    return v


class Locked(Exception):
    pass


class lock_held:
    """Non-blocking exclusive lock on state/tree.lock; a second sender fails at once instead of overlapping."""
    def __init__(self, path=None):
        self.path = path or LOCK

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "a+")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise Locked("another tree command is sending right now")
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def do_phone(code, cmd, arg, param, b, args, settings, out=print):
    """One phone-style send (any command byte): kill switch, lock, next A, send, remember A and the last command. Exit code."""
    label = code or "raw 0x%02X" % cmd
    if os.path.exists(DISABLED):
        out("kill switch present (%s); not sending" % DISABLED)
        return 3
    if args.dry_run:
        a = next_a(load_state())
        out("%s, phone style (cmd %02x, A %02x, B %02x)" % (label, cmd, a, b))
        send(settings, phone_packet(cmd, a, b, arg, param, ident_of(settings)), dry_run=True, out=out)
        return 0
    try:
        with lock_held():
            state = load_state()
            a = next_a(state)
            if code == "dimmer" and b == 0x01:
                # the stock app sent the Dimmer with B one higher per press (see docs/PROTOCOL.md), not a fixed 01
                b = (int(state.get("dimmer_count", 0)) % 255) + 1
                state["dimmer_count"] = b
            send(settings, phone_packet(cmd, a, b, arg, param, ident_of(settings)), out=out)
            state["a_counter"] = a
            state["last"] = {"code": label, "variant": a, "at": datetime.datetime.now().isoformat(timespec="seconds")}
            if code == "power":
                state["power"] = "off" if state.get("power") == "on" else "on"
            save_state(state)
            log("sent %s phone style cmd %02x A %02x B %02x arg %02x param %02x" % (label, cmd, a, b, arg, param))
            tail = " Power is now guessed %s %s" % (state.get("power", "unknown"), GUESS_NOTE) if code == "power" else ""
            out("sent %s (phone style, A %02x).%s" % (label, a, tail))
            return 0
    except Locked as e:
        out(str(e))
        return 4
    except TreeError as e:
        log("failed %s: %s" % (label, e))
        out("not sent: %s" % e)
        return 1


def do_send(code, args, settings, out=print):
    """One command: kill switch, lock, pick the next variant, send, then remember it. Returns an exit code."""
    if style_of(args, settings) == "phone":
        return do_phone(code, command_byte(settings, code), 0xFF, 0x08, 0x01, args, settings, out)
    if code != "power" and code not in settings["modes"]:      # no published packets for this one: a published-style raw packet
        return do_raw(command_byte(settings, code), 0xFF, 0x08, None, args, settings, out, label=code)
    if os.path.exists(DISABLED):
        out("kill switch present (%s); not sending" % DISABLED)
        return 3
    if args.dry_run:
        hexstr, idx = pick(settings, code, load_state())
        out("%s, variant %d" % (code, idx))
        send(settings, hexstr, dry_run=True, out=out)
        return 0
    try:
        with lock_held():
            state = load_state()
            hexstr, idx = pick(settings, code, state)
            send(settings, hexstr, out=out)
            state["variant"] = (idx + 1) % 6
            state["last"] = {"code": code, "variant": idx, "at": datetime.datetime.now().isoformat(timespec="seconds")}
            if code == "power":
                state["power"] = "off" if state.get("power") == "on" else "on"
            save_state(state)
            log("sent %s variant %d" % (code, idx))
            out("sent %s (variant %d). Power is now guessed %s %s" % (code, idx, state.get("power", "unknown"), GUESS_NOTE))
            return 0
    except Locked as e:
        out(str(e))
        return 4
    except TreeError as e:
        log("failed %s: %s" % (code, e))
        out("not sent: %s" % e)
        return 1


def do_raw(cmd, arg, param, b, args, settings, out=print, label=None):
    """One raw command number: phone style (default) or published style (a fresh random counter, B = counter). Returns an exit code."""
    if style_of(args, settings) == "phone":
        return do_phone(label, cmd, arg, param, 0x01 if b is None else b, args, settings, out)
    label = label or "raw 0x%02X" % cmd
    if os.path.exists(DISABLED):
        out("kill switch present (%s); not sending" % DISABLED)
        return 3
    if args.dry_run:
        hexstr = raw_packet(cmd, arg, param, fresh_counter(load_state().get("raw_counter")), b)
        out("%s (arg %02X, param %02X)" % (label, arg, param))
        send(settings, hexstr, dry_run=True, out=out)
        return 0
    try:
        with lock_held():
            state = load_state()
            counter = fresh_counter(state.get("raw_counter"))
            send(settings, raw_packet(cmd, arg, param, counter, b), out=out)
            state["raw_counter"] = counter
            state["last"] = {"code": label, "variant": counter, "at": datetime.datetime.now().isoformat(timespec="seconds")}
            save_state(state)
            log("sent %s arg %02X param %02X counter %02X" % (label, arg, param, counter))
            out("sent 0x%02X (arg %02X, param %02X)" % (cmd, arg, param))
            return 0
    except Locked as e:
        out(str(e))
        return 4
    except TreeError as e:
        log("failed %s: %s" % (label, e))
        out("not sent: %s" % e)
        return 1


def main(argv=None, out=print):
    ap = argparse.ArgumentParser(prog="tree.py", description="LEDUP Christmas tree over BLE advertisements")
    ap.add_argument("--dry-run", action="store_true", help="print the btmgmt commands, run nothing")
    ap.add_argument("--style", choices=STYLES, default=None, help="phone (default from settings): the iPhone app's plaintext; published: the 36 captured packets")
    ap.add_argument("--force", action="store_true", help="on/off: send the toggle even when the guess already says so")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("power", help="toggle the tree")
    sub.add_parser("on", help="best effort, from the remembered state")
    sub.add_parser("off", help="best effort, from the remembered state")
    m = sub.add_parser("mode", help="set a mode")
    m.add_argument("name")
    r = sub.add_parser("raw", help="send any command number 00-FF (B defaults to 01 in phone style)")
    r.add_argument("hexcmd", help="command number in hex, 00-FF")
    r.add_argument("--arg", default="ff", help="argument byte in hex (default ff)")
    r.add_argument("--param", default="08", help="param byte in hex (default 08)")
    r.add_argument("--b", default=None, help="B byte in hex (phone style default 01; published style default = the counter)")
    sub.add_parser("list", help="modes, remembered state, next variant")
    s = sub.add_parser("set-state", help="correct the remembered power guess, sending nothing")
    s.add_argument("value", choices=["on", "off", "unknown"])
    args = ap.parse_args(argv)
    settings = load_settings()

    if args.cmd == "list":
        st = load_state()
        out("modes: " + ", ".join(mode_names(settings)))
        out("style: %s" % style_of(args, settings))
        out("power guess: %s %s; next variant: %d; next A: %s; last: %s" % (st.get("power", "unknown"), GUESS_NOTE, int(st.get("variant", 0)) % 6,
                                                                              "%02x" % next_a(st) if "a_counter" in st else "random", st.get("last")))
        out("kill switch: %s" % ("PRESENT (%s)" % DISABLED if os.path.exists(DISABLED) else "absent"))
        return 0
    if args.cmd == "set-state":
        st = load_state()
        if args.value == "unknown":
            st.pop("power", None)
        else:
            st["power"] = args.value
        save_state(st)
        out("power guess set to %s %s" % (args.value, GUESS_NOTE))
        return 0
    if args.cmd == "power":
        return do_send("power", args, settings, out)
    if args.cmd in ("on", "off"):
        guess = load_state().get("power")
        if guess == args.cmd and not args.force:
            out("the remembered state already says %s, so nothing was sent %s; use --force to send anyway" % (args.cmd, GUESS_NOTE))
            return 0
        rc = do_send("power", args, settings, out)
        if rc == 0 and not args.dry_run:
            st = load_state()
            st["power"] = args.cmd   # a toggle from an unknown state is trusted to land on what was asked
            save_state(st)
            out("recorded %s %s" % (args.cmd, GUESS_NOTE))
        return rc
    if args.cmd == "raw":
        try:
            vals = [hexbyte(args.hexcmd), hexbyte(args.arg), hexbyte(args.param), None if args.b in (None, "") else hexbyte(args.b)]
        except ValueError:
            out("hexcmd, --arg, --param and --b must each be one byte in hex (00-FF)")
            return 2
        return do_raw(vals[0], vals[1], vals[2], vals[3], args, settings, out)
    if args.cmd == "mode":
        if args.name not in mode_names(settings):
            out("unknown mode %r; modes: %s" % (args.name, ", ".join(mode_names(settings))))
            return 2
        return do_send(args.name, args, settings, out)
    return 2


if __name__ == "__main__":
    sys.exit(main())
