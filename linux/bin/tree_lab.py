"""tree_lab: the Lab page's notes. You probe command numbers 00-FF and record a verdict and a note per code.

    notes()                the 256 codes merged: saved entries over the pre-filled stock-app buttons
    save(code, fields)     keep one code's verdict, note, arg, param and B in state/lab-notes.json (git-ignored; only the app writes it)
    export_text()          a plain-text list: your notes, app buttons, codes assumed to do nothing, untested ranges
    record_press(code)     count one Lab send of a code (n and last time), kept with the notes
    presses()              {'0x2c': {'n': 3, 'last': iso}} (counted from the app log for sends made before counting began)

A code with presses but no verdict or note of your own is "assumed" heard-but-no-effect: a faint flash only means the tree heard the packet.

Python 3.9, standard library only.
"""
import datetime
import json
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

ROOT = os.path.dirname(HERE)
NOTES = os.path.join(ROOT, "state", "lab-notes.json")
APP_LOG = os.path.join(ROOT, "logs", "tree-app.log")
LOCK = threading.RLock()       # notes and presses share one file; the app takes its note lock and its send lock separately
VERDICTS = {"nothing": "nothing", "faint": "heard, no effect", "bright": "bright flash", "newmode": "new mode",
            "same": "same as a known mode", "off": "turns off", "unsure": "unsure"}
DID_SOMETHING = ("faint", "bright", "newmode", "same", "off")
DID_MORE = ("bright", "newmode", "same", "off")
ALIASES = {"faint flash": "faint", "heard, no effect": "faint"}      # older saved values
MAX_NOTE = 1000
DEFAULT_ARG, DEFAULT_PARAM, DEFAULT_B = "ff", "08", "01"
PREFILLED_TAG = "pre-filled from one tree; confirm on yours"


def _p(verdict, note):
    return {"verdict": verdict, "note": note}


def _app(name, verdict, extra=""):
    note = "app button: %s (heard from one iPhone running the stock app)" % name
    return _p(verdict, note + ("; " + extra if extra else ""))


# The stock app's buttons and what they did on the one tree this was built with. Your model may map them differently:
# listen to your own phone (docs/MAPPING-YOUR-TREE.md) and overwrite these with your own notes.
PREFILL = {
    0x10: _p("off", "power (0x10 from the published captures; not pressed in the phone listening session)"),
    0x16: _app("Steady warm white", "same"),
    0x13: _app("Steady multicolor", "same"),
    0x0C: _app("Twinkle warm white", "same"),
    0x19: _app("Slow fade warm white", "same"),
    0x14: _app("Slow fade multicolor", "same"),
    0xAA: _app("Demo", ""),
    0x11: _app("Dimmer", "faint", "only a faint flash on this tree, in the stock app too; this model appears not to dim"),
    0x0E: _app("Timer", "faint", "the tree flashes faintly; the stock timer's hours are not mapped"),
    0x0A: _app("Slow color variable", "newmode"),
    0x18: _app("Fast flip", "newmode", "only worked in phone style (ident, counter A, B 01)"),
    0x06: _app("Slow flip", "newmode", "only worked in phone style (ident, counter A, B 01)"),
    0x07: _app("Slow fade colors", "newmode"),
}


def key(code):
    return "0x%02x" % code


def parse_code(value):
    """0-255 from an int or a hex string like '0x1d' or '1d'; None if bad."""
    try:
        v = value if isinstance(value, int) and not isinstance(value, bool) else int(str(value).strip(), 16)
    except ValueError:
        return None
    return v if 0 <= v <= 0xFF else None


def _hexbyte(value, default):
    try:
        v = int(str(value if value not in (None, "") else default).strip(), 16)
    except ValueError:
        return None
    return "%02x" % v if 0 <= v <= 0xFF else None


def _verdict(v):
    v = str(v or "")
    return ALIASES.get(v, v)


def _read_all(path=None):
    try:
        with open(path or NOTES, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    out = dict(d)
    out["codes"] = d.get("codes") if isinstance(d.get("codes"), dict) else {}
    out["presses"] = d.get("presses") if isinstance(d.get("presses"), dict) else {}
    return out


def _write_all(data, path=None):
    path = path or NOTES
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def load(path=None):
    return _read_all(path)["codes"]


LOG_LINE = re.compile(r"^(\S+) (\{.*\}) -> (\d+) ")


def from_app_log(log_path=None):
    """Press counts from the app log: each accepted (200) 'raw' action, which only the Lab sends. {'0x2c': {'n', 'last'}}."""
    out = {}
    try:
        with open(log_path or APP_LOG, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        m = LOG_LINE.match(line)
        if not m or m.group(3) != "200":
            continue
        try:
            payload = json.loads(m.group(2))
        except ValueError:
            continue
        code = parse_code(payload.get("code")) if isinstance(payload, dict) and payload.get("action") == "raw" else None
        if code is not None:
            e = out.setdefault(key(code), {"n": 0, "last": ""})
            e["n"] += 1
            e["last"] = m.group(1)
    return out


def _with_backfill(data):
    """The stored presses, or the counts from the app log if counting has not begun (nothing written)."""
    return data["presses"] if data.get("backfilled") else from_app_log()


def presses(path=None):
    with LOCK:
        return _with_backfill(_read_all(path))


def record_press(code, path=None, now=None):
    """Count one Lab send of `code`. The first call also writes the backfill from the app log (sends made before counting began)."""
    c = parse_code(code)
    if c is None:
        return False
    stamp = (now or datetime.datetime.now()).isoformat(timespec="seconds")
    with LOCK:
        data = _read_all(path)
        if not data.get("backfilled"):
            data["presses"] = from_app_log()
            data["backfilled"] = stamp
        e = data["presses"].setdefault(key(c), {"n": 0, "last": ""})
        e["n"] = int(e.get("n") or 0) + 1
        e["last"] = stamp
        _write_all(data, path)
    return True


def assumed_text(n):
    if n >= 2:
        return "heard, no effect (assumed: pressed %d times, no note)" % n
    return "probably no effect, pressed once"


def is_app_button(code):
    note = PREFILL.get(code, {}).get("note", "")
    return note.startswith("app button") or note.startswith("power (")


def notes(path=None):
    """{'0x00': {verdict, note, arg, param, b, prefilled, updated, presses, last_press, assumed, assumed_text}, ...} for all 256 codes.
    assumed is '' (not assumed), 'firm' (pressed twice or more) or 'weak' (pressed once): no verdict or note of your own and at least one press."""
    with LOCK:
        data = _read_all(path)
        counts = _with_backfill(data)
    saved = data["codes"]
    out = {}
    for code in range(256):
        e = {"verdict": "", "note": "", "arg": DEFAULT_ARG, "param": DEFAULT_PARAM, "b": DEFAULT_B, "prefilled": False, "updated": "",
             "presses": 0, "last_press": "", "assumed": "", "assumed_text": ""}
        if code in PREFILL:
            e.update(PREFILL[code])
            e["prefilled"] = True
        s = saved.get(key(code))
        if isinstance(s, dict):
            e.update({k: s[k] for k in ("verdict", "note", "arg", "param", "b", "updated") if k in s})
            e["prefilled"] = False
        e["verdict"] = _verdict(e["verdict"])
        pr = counts.get(key(code)) if isinstance(counts.get(key(code)), dict) else {}
        n = int(pr.get("n") or 0)
        e["presses"], e["last_press"] = n, str(pr.get("last") or "")
        own = not e["prefilled"] and bool(e["verdict"] or e["note"])
        if n and not own and not is_app_button(code) and e["verdict"] != "nothing":
            e["verdict"], e["note"] = "", ""
            e["assumed"] = "firm" if n >= 2 else "weak"
            e["assumed_text"] = assumed_text(n)
        out[key(code)] = e
    return out


def save(code, fields, path=None, now=None):
    """Store one code. Returns (ok, message). Unknown verdicts, long notes and bad hex are refused."""
    path = path or NOTES
    c = parse_code(code)
    if c is None:
        return False, "code must be 00-FF"
    verdict = _verdict(fields.get("verdict"))
    if verdict and verdict not in VERDICTS:
        return False, "unknown verdict"
    note = str(fields.get("note") or "")
    if len(note) > MAX_NOTE:
        return False, "note is too long (%d characters at most)" % MAX_NOTE
    arg, param, b = (_hexbyte(fields.get("arg"), DEFAULT_ARG), _hexbyte(fields.get("param"), DEFAULT_PARAM),
                     _hexbyte(fields.get("b"), DEFAULT_B))
    if arg is None or param is None or b is None:
        return False, "arg, param and B must each be one byte in hex (00-FF)"
    with LOCK:
        data = _read_all(path)
        data["codes"][key(c)] = {"verdict": verdict, "note": note, "arg": arg, "param": param, "b": b,
                                 "updated": (now or datetime.datetime.now()).isoformat(timespec="seconds")}
        _write_all(data, path)
    return True, "Saved %s." % key(c)


def interesting(path=None):
    """Only the codes that have a verdict, a note or an assumed verdict, in code order."""
    return {k: v for k, v in notes(path).items() if v["verdict"] or v["note"] or v["assumed"]}


def _ranges(codes):
    out, i = [], 0
    while i < len(codes):
        j = i
        while j + 1 < len(codes) and codes[j + 1] == codes[j] + 1:
            j += 1
        out.append("0x%02x" % codes[i] if i == j else "0x%02x-0x%02x" % (codes[i], codes[j]))
        i = j + 1
    return out


def _row(k, v):
    extra = "" if (v["arg"], v["param"], v["b"]) == (DEFAULT_ARG, DEFAULT_PARAM, DEFAULT_B) else " [arg %s, param %s, B %s]" % (v["arg"], v["param"], v["b"])
    return "%s  %-20s %s%s" % (k, VERDICTS.get(v["verdict"], "untested"), v["note"], extra)


def export_text(path=None):
    """Your own notes, app buttons, the assumed-no-effect codes on one line, then untested ranges."""
    own, apps, assumed, untested = [], [], [], []
    for k, v in notes(path).items():
        c = int(k, 16)
        if v["assumed"]:
            assumed.append((k, v))
        elif not (v["verdict"] or v["note"]):
            untested.append(c)
        elif v["prefilled"]:
            apps.append(_row(k, v))
        else:
            own.append(_row(k, v) + ("  [pressed %d times]" % v["presses"] if v["presses"] else ""))
    lines = ["Christmas tree Lab notes (a faint flash only means the tree heard the packet)", "", "Your own notes (%d):" % len(own)] + own
    lines += ["", "App buttons (%d):" % len(apps)] + apps
    lines += ["", "Heard, no effect, assumed from presses with no note (%d; code x presses, ? = pressed once, probably):" % len(assumed)]
    if assumed:
        lines.append(", ".join("%s x%d%s" % (k[2:], v["presses"], "" if v["assumed"] == "firm" else "?") for k, v in assumed))
    lines += ["", "Untested (%d): %s" % (len(untested), ", ".join(_ranges(untested)) or "none")]
    return "\n".join(lines) + "\n"
