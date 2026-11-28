#!/usr/bin/env python3
"""tree_listen: hear what the stock LEDUP app sends, and decode it.

    python3 tree_listen.py listen SECONDS    (5-300; press buttons in the stock app meanwhile)

The method that worked: a raw HCI extended scan with duplicates kept (the kernel's own scan drops repeats, and the
app repeats each press), `btmon` logging to a temp file under state/, `hcitool` given a pty, and the scan switched off again afterwards, always. It holds
state/tree.lock for the whole time, so it refuses while a send is running and a send is refused while it listens. Both advertisement forms are decoded:
the iPhone app (list of 16-bit service UUIDs, seed 0x0b) and Android (manufacturer data 0xFFF0, seed 0x76). Only packets with a good CRC count; the
result is the distinct packets, each with the time it was first heard, how often, command, A, B, arg, param and ident. Nothing is sent. Python 3.9.
"""
import datetime
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledup_codec  # noqa: E402
import tree  # noqa: E402

MIN_SECONDS, MAX_SECONDS = 5, 300
HCI = tree.PRIV + ["hcitool", "cmd"]
SCAN_OFF = ["0x08", "0x0042", "00", "00", "00", "00", "00", "00"]
SCAN_PARAMS = ["0x08", "0x0041", "00", "00", "01", "00", "10", "00", "10", "00"]     # own address public, passive, 1M, interval/window 10 ms
SCAN_ON = ["0x08", "0x0042", "01", "00", "00", "00", "00", "00"]                      # enable, filter-duplicates OFF, no duration
IOS_HEAD = ledup_codec.IOS_HEAD
ANDROID_HEAD = ledup_codec.AD_HEAD
HEADER = re.compile(r"^>\s+HCI Event:.*\[hci\d+\]\s+(\d+\.\d+)")
STATE_DIR = os.path.join(os.path.dirname(HERE), "state")


class ListenError(Exception):
    pass


def start_btmon(path, seconds):
    """Start btmon (as root, self-ending) writing to `path`; returns the Popen. Tests replace it."""
    f = open(path, "wb")
    try:
        return subprocess.Popen(tree.PRIV + ["timeout", str(int(seconds) + 3), "btmon"], stdout=f, stderr=subprocess.STDOUT)
    finally:
        f.close()


BTMON = start_btmon
RUNNER = None          # None: tree.RUNNER at call time (the pty runner); tests set their own
SLEEP = time.sleep


def _run(args):
    return (RUNNER or tree.RUNNER)(HCI + list(args))


HEXLINE = re.compile(r"^ {8}((?:[0-9a-f]{2} ){0,15}[0-9a-f]{2})(?: {2}.*| *)$")
UUID_LINE = re.compile(r"\(0x([0-9a-f]{4})\)\s*$", re.I)


def _bytes_of(line):
    """The bytes of one btmon hex-dump line ('        02 01 1a ...  ascii'), or None if the line is not one. The ascii column is ignored
    whatever it holds (it can hold ':' or look like hex), so at most 16 bytes are read from the fixed-width hex field."""
    m = HEXLINE.match(line.rstrip("\r\n"))
    return list(bytes.fromhex(m.group(1).replace(" ", ""))) if m else None


def parse(text):
    """[(seconds, bytes)] one per HCI event that carries advertising data, from btmon's text. Two layouts are read: the raw hex dump
    after 'Data length:' and, when an event has no dump, the parsed '16-bit Service UUIDs' list (each UUID is two bytes, little-endian,
    behind the flags and the 1b 03 header the iPhone form starts with)."""
    events, cur, in_uuids = [], None, False
    for line in text.splitlines():
        m = HEADER.match(line)
        if m:
            in_uuids = False
            cur = [float(m.group(1)), bytearray(), bytearray()]
            events.append(cur)
            continue
        if cur is not None:
            b = _bytes_of(line)
            if b:
                cur[1].extend(b)
                continue
            if "16-bit Service UUIDs" in line:
                in_uuids = True
                continue
            u = UUID_LINE.search(line) if in_uuids else None
            if u:
                cur[2].extend(bytes.fromhex(u.group(1))[::-1])
            else:
                in_uuids = False
    out = []
    for t, dump, uuids in events:
        if dump:
            out.append((t, bytes(dump)))
        elif uuids:
            out.append((t, IOS_HEAD + bytes(uuids)))
    return out


def decode_events(events):
    """Distinct decoded packets (good CRC, known prefix) in time order: [{t, count, form, command, A, B, arg, param, ident, plain}]."""
    seen = {}
    for t, data in events:
        found = []
        i = data.find(IOS_HEAD)
        if i >= 0 and len(data) >= i + 21:
            found.append(("phone", ledup_codec.decode_ios(data[i:i + 21].hex())))
        j = data.find(ANDROID_HEAD)
        if j >= 0 and len(data) >= j + 20:
            found.append(("android", ledup_codec.decode(data[j:j + 20].hex())))
        for form, d in found:
            if not (d["crc_ok"] and d["prefix_ok"]):
                continue
            row = seen.get(d["plain_hex"])
            if row:
                row["count"] += 1
                continue
            seen[d["plain_hex"]] = {"t": t, "count": 1, "form": form, "command": d["command"], "A": d["A"], "B": d["B"],
                                    "arg": d["arg"], "param": d["param"], "ident": d["ident"], "plain": d["plain_hex"]}
    return sorted(seen.values(), key=lambda r: r["t"])


def label_for(command, settings):
    for code, meta in (settings.get("commands") or {}).items():
        if int(str(meta["cmd"]), 16) == command:
            return meta.get("label") or code
    return ""


def present(rows, start, settings):
    """Rows as plain data for the page and the CLI: hex strings, a clock time, the button's name when known."""
    out = []
    for r in rows:
        clock = (start + datetime.timedelta(seconds=r["t"])).strftime("%H:%M:%S")
        out.append({"t": round(r["t"], 1), "time": clock, "form": r["form"], "count": r["count"], "command": "%02x" % r["command"],
                    "label": label_for(r["command"], settings), "A": "%02x" % r["A"], "B": "%02x" % r["B"], "arg": "%02x" % r["arg"],
                    "param": "%02x" % r["param"], "ident": r["ident"]})
    return out


def listen(seconds, now=None):
    """Listen for `seconds`. Returns (0, rows) or (code, message): 1 could not scan, 4 a send holds the lock."""
    seconds = max(MIN_SECONDS, min(MAX_SECONDS, int(seconds)))
    start = now or datetime.datetime.now()
    try:
        with tree.lock_held():
            return 0, present(_listen_locked(seconds), start, tree.load_settings())
    except tree.Locked as e:
        return 4, str(e)
    except ListenError as e:
        return 1, "could not listen: %s" % e


def _listen_locked(seconds):
    os.makedirs(STATE_DIR, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="listen-", suffix=".log", dir=STATE_DIR)
    os.close(fd)
    proc = None
    try:
        proc = BTMON(path, seconds)
        SLEEP(1)
        _run(SCAN_OFF)                                   # a scan left on by something else would make the next two refuse
        for args in (SCAN_PARAMS, SCAN_ON):
            rc, text = _run(args)
            if rc != 0:
                raise ListenError("hcitool failed (rc %s): %s. Is the adapter powered with LE on?" % (rc, text.strip()[-200:]))
        SLEEP(seconds)
    finally:
        try:
            _run(SCAN_OFF)                               # always
        except Exception:
            pass
        SLEEP(2)
        if proc is not None:
            try:
                proc.wait(timeout=seconds + 10)
            except Exception:
                pass
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            text = ""
        try:
            os.unlink(path)
        except OSError:
            pass
    return decode_events(parse(text))


def main(argv=None, out=print):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2 or argv[0] != "listen" or not argv[1].isdigit():
        out("usage: tree_listen.py listen SECONDS")
        return 2
    rc, result = listen(int(argv[1]))
    if rc != 0:
        out(result)
        return rc
    out("heard %d distinct packet%s" % (len(result), "" if len(result) == 1 else "s"))
    for r in result:
        out("%s  %-6s x%-3d cmd %s %-22s A %s  B %s  arg %s  param %s  ident %s" % (
            r["time"], r["form"], r["count"], r["command"], r["label"], r["A"], r["B"], r["arg"], r["param"], r["ident"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
