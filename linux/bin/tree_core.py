"""tree_core: what the Christmas-tree web app and its scheduled runner share .

    view(now)                     the whole screen as data: power guess, last command, buttons (from settings/tree.json), schedule
    run(argv)                     one tree.py command through tree.main (argv list, no shell) -> (exit code, text)
    act(payload)                  one app action: power, mode, raw, lab-note, set-state, schedule, listen -> (http status, {ok, message, ...})
    fire(event, sched, now)       a scheduled on/off, the way the schedule's setting says
    tick(now)                     what `tree_schedule.py tick` does once a minute

The schedule lives in state/schedule.json (untracked, written only by the app). tree.py does every send (lock, kill switch, variants).
Python 3.9, standard library only.
"""
import datetime
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tree  # noqa: E402
import tree_lab  # noqa: E402
import tree_listen  # noqa: E402

SCHEDULE = os.path.join(os.path.dirname(HERE), "state", "schedule.json")
GRACE_MINUTES = 30          # a scheduled time missed by more than this (machine off, service stopped) is skipped, never run late
BEHAVIOURS = {
    "power_then_mode": "If the tree is probably off: power, then the mode",
    "mode_only": "Just send the mode (it may switch the tree on by itself)",
    "power_only": "Just toggle power if the tree is probably off",
}
DEFAULT_SCHEDULE = {"enabled": False, "on": "", "off": "", "on_mode": "", "on_behaviour": "power_then_mode", "fired": {}}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
REASONS = {1: "Bluetooth send failed", 2: "unknown mode", 3: "kill switch is on", 4: "another command is sending right now"}


def pretty(code):
    return code.replace("-", " ").replace("_", " ").capitalize()


def buttons(settings=None):
    """[{code, label, group, hint, unconfirmed}] for every command under `commands` in settings/tree.json except power, in file order."""
    settings = settings or tree.load_settings()
    out = []
    for code in tree.mode_names(settings):
        meta = settings["commands"][code]
        out.append({"code": code, "label": meta.get("label") or pretty(code), "group": meta.get("group") or "main",
                    "hint": meta.get("hint") or "", "unconfirmed": bool(meta.get("unconfirmed"))})
    return out


def groups(settings=None):
    """[{code, label}] in display order: the groups named in settings, then any group a button uses that is not named."""
    settings = settings or tree.load_settings()
    out = [{"code": g["code"], "label": g.get("label") or pretty(g["code"])} for g in settings.get("groups") or []]
    seen = {g["code"] for g in out}
    for b in buttons(settings):
        if b["group"] not in seen:
            seen.add(b["group"])
            out.append({"code": b["group"], "label": pretty(b["group"])})
    return out


def run(argv):
    """One tree.py command. Returns (exit code, its output as one string). tree.py's lock allows one at a time."""
    lines = []
    rc = tree.main(list(argv), out=lines.append)
    return rc, "\n".join(lines)


def load_schedule(path=None):
    s = dict(DEFAULT_SCHEDULE)
    try:
        with open(path or SCHEDULE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            s.update(data)
    except (OSError, ValueError):
        pass
    if not isinstance(s.get("fired"), dict):
        s["fired"] = {}
    return s


def save_schedule(s, path=None):
    path = path or SCHEDULE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, path)


def view(now=None):
    now = now or datetime.datetime.now()
    settings = tree.load_settings()
    st = tree.load_state()
    sched = load_schedule()
    return {
        "power": st.get("power") or "unknown",
        "last": st.get("last"),
        "buttons": buttons(settings),
        "groups": groups(settings),
        "style": tree.style_of(None, settings),
        "killed": os.path.exists(tree.DISABLED),
        "schedule": {k: sched[k] for k in ("enabled", "on", "off", "on_mode", "on_behaviour")},
        "behaviours": [{"code": k, "label": v} for k, v in BEHAVIOURS.items()],
        "now": now.isoformat(timespec="seconds"),
    }


def _result(rc, text, extra=None):
    out = {"ok": rc == 0, "message": text.strip().splitlines()[-1] if text.strip() else ""}
    if rc != 0:
        out["message"] = "Not sent: %s. %s" % (REASONS.get(rc, "failed (code %s)" % rc), out["message"])
    out.update(extra or {})
    return (200 if rc == 0 else 409 if rc in (3, 4) else 502 if rc == 1 else 400), out


def set_schedule(payload, now=None):
    now = now or datetime.datetime.now()
    modes = tree.mode_names(tree.load_settings())
    sched = load_schedule()
    for key in ("on", "off"):
        v = str(payload.get(key, sched[key]) or "").strip()
        if v and not TIME_RE.match(v):
            return 400, {"ok": False, "message": "%s time must look like 18:30" % key.upper()}
        if v != sched[key]:
            sched[key] = v
            sched["fired"].pop(key, None)
        if v and v <= now.strftime("%H:%M"):
            sched["fired"][key] = now.date().isoformat()     # already past today: wait for tomorrow
    mode = str(payload.get("on_mode", sched["on_mode"]) or "")
    if mode and mode not in modes:
        return 400, {"ok": False, "message": "unknown mode %r" % mode}
    beh = str(payload.get("on_behaviour", sched["on_behaviour"]))
    if beh not in BEHAVIOURS:
        return 400, {"ok": False, "message": "unknown behaviour %r" % beh}
    sched.update({"enabled": bool(payload.get("enabled", sched["enabled"])), "on_mode": mode, "on_behaviour": beh})
    save_schedule(sched)
    return 200, {"ok": True, "message": "Schedule saved." if sched["enabled"] else "Schedule saved (switched off)."}


def act(payload, now=None):
    """One app action. Returns (http status, body)."""
    kind = payload.get("action")
    style = payload.get("style")
    if style not in (None, "") and style not in tree.STYLES:
        return 400, {"ok": False, "message": "style must be phone or published"}
    pre = ["--style", style] if style else []
    if kind == "power":
        rc, text = run(pre + ["power"])
        return _result(rc, text)
    if kind == "mode":
        rc, text = run(pre + ["mode", str(payload.get("name", ""))])
        return _result(rc, text)
    if kind == "listen":
        return listen(payload)
    if kind == "raw":
        code = tree_lab.parse_code(payload.get("code"))
        if code is None:
            return 400, {"ok": False, "message": "code must be 00-FF"}
        argv = pre + ["raw", "%02x" % code]
        for opt in ("arg", "param", "b"):
            if payload.get(opt) not in (None, ""):
                argv += ["--" + opt, str(payload[opt])]
        rc, text = run(argv)
        if rc == 0:
            tree_lab.record_press(code)
        return _result(rc, text)
    if kind == "lab-note":
        ok, msg = tree_lab.save(payload.get("code"), payload)
        return (200 if ok else 400), {"ok": ok, "message": msg}
    if kind == "set-state":
        value = payload.get("value")
        if value not in ("on", "off", "unknown"):
            return 400, {"ok": False, "message": "value must be on, off or unknown"}
        rc, text = run(["set-state", value])
        return _result(rc, text)
    if kind == "schedule":
        return set_schedule(payload, now)
    return 400, {"ok": False, "message": "unknown action"}


def listen(payload):
    """The Lab's 'Listen 60 s': (status, {ok, message, presses}). Decoded presses are distinct packets with time, command, A, B, arg, param, ident."""
    try:
        seconds = int(payload.get("seconds", 60))
    except (TypeError, ValueError):
        return 400, {"ok": False, "message": "seconds must be a number"}
    rc, result = tree_listen.listen(seconds)
    if rc != 0:
        return (409 if rc in (3, 4) else 502), {"ok": False, "message": result, "presses": []}
    rows = result
    msg = "Heard %d button press%s." % (len(rows), "" if len(rows) == 1 else "es") if rows else "Heard no presses from the stock app."
    return 200, {"ok": True, "message": msg, "presses": rows}


def fire(event, sched):
    """A scheduled on or off. Returns (ok, text). OFF sends power only if the guess says on; ON follows sched['on_behaviour']."""
    if event == "off":
        rc, text = run(["off"])
        return rc == 0, text
    mode = sched.get("on_mode") or ""
    beh = sched.get("on_behaviour") or "power_then_mode"
    said = []
    if beh in ("power_then_mode", "power_only") and tree.load_state().get("power") != "on":
        rc, text = run(["on"])
        if rc != 0:
            return False, text
        said.append(text)
        if beh == "power_then_mode" and mode:
            tree.SLEEP(1)
    if beh in ("power_then_mode", "mode_only") and mode:
        rc, text = run(["mode", mode])
        if rc != 0:
            return False, text
        said.append(text)
    return True, "\n".join(said) or "nothing to send (already probably on, or no mode chosen)"


def tick(now=None, log=print):
    """Fire each due event once a day. Returns the list of events fired. A failure is retried on the next tick until the grace ends."""
    now = now or datetime.datetime.now()
    sched = load_schedule()
    fired = []
    if not sched["enabled"]:
        return fired
    today = now.date().isoformat()
    for event in ("on", "off"):
        t = sched.get(event)
        if not t or not TIME_RE.match(t) or sched["fired"].get(event) == today:
            continue
        due = datetime.datetime.combine(now.date(), datetime.time(int(t[:2]), int(t[3:])))
        late = (now - due).total_seconds() / 60.0
        if late < 0 or late > GRACE_MINUTES:
            continue
        ok, text = fire(event, sched)
        log("%s %s: %s" % (event.upper(), "sent" if ok else "FAILED", text.strip().splitlines()[-1] if text.strip() else ""))
        if ok:
            sched = load_schedule()       # the app may have edited it while the send ran
            sched["fired"][event] = today
            save_schedule(sched)
            fired.append(event)
    return fired
