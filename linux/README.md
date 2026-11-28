# linux/: control a LEDUP tree from a Linux machine

A self-contained, standard-library Python 3.9+ tool that sends the tree's Bluetooth LE advertisements from any Linux machine with BlueZ and a
Bluetooth LE adapter. No ESP32 needed. Licensed MIT, see [LICENSE-MIT](LICENSE-MIT) (this applies only to the files this branch adds, not to
`../ledup_bridge.yaml`). Background: [../docs/PROTOCOL.md](../docs/PROTOCOL.md).

Nothing here is affiliated with the tree's maker. The radio link is one-way and the tree never answers, so on/off is only a guess.

## Requirements

* Linux with BlueZ's command-line tools: `btmgmt`, `btmon`, `hcitool` (on Debian/Ubuntu: the `bluez` package; `hcitool` may be in `bluez-deprecated`
  or similar on newer releases) and `script` (util-linux).
* A Bluetooth LE adapter, powered with LE on. `bluetooth.service` does not need to run.
* Root for those three tools. See *Permissions*.
* Python 3.9 or newer. Nothing to install: everything is in this folder.

## Quick start

```
cd linux
sudo btmgmt le on && sudo btmgmt power on       # once per boot (see systemd/tree-adapter.service to automate)
python3 bin/tree.py --dry-run power             # prints the btmgmt commands, sends nothing
python3 bin/tree.py power                       # toggle the tree
python3 bin/tree.py mode steady-ww              # a mode by name (names are the keys under "commands" in settings/tree.json)
python3 bin/tree.py raw 16                      # any command number, hex 00-FF [--arg HEX] [--param HEX] [--b HEX]
python3 bin/tree.py on | off                    # best effort from the remembered state (--force to send anyway)
python3 bin/tree.py list                        # modes, style, power guess, kill switch
python3 bin/tree.py set-state on|off|unknown    # correct the remembered guess without sending
python3 bin/tree.py --style published mode steady-ww    # the 36 published packets for this one send
```

A send runs `btmgmt add-adv -g -d HEX 1`, holds it for 3 seconds, then `btmgmt rm-adv 1`, always (also after an error). `btmgmt` is run
under a pseudo-terminal because it hangs with no output when its stdin is not a terminal (a service, cron, `</dev/null`). Exit codes: 0 ok,
1 send failed, 2 bad mode, 3 kill switch, 4 another send in progress.

**Styles** (`"style"` in `settings/tree.json`, or `--style` before the verb):

* `phone` (default): the plaintext the stock iPhone app sends (ident from `"ident"`, a counter A that goes up by one per send and is kept in
  `state/tree.json`, B = `01`) carried in the Android transport. Every command is built from the `commands` table.
* `published`: the 36 packets from the original sketch (power and five modes). Any other command goes out as a published-style raw packet
  (ident `ff ff ff`, random A, B = A). Some commands are ignored in this style on at least one tree; see PROTOCOL.md.

## Files

| path | what |
|---|---|
| `bin/tree.py` | sender CLI |
| `bin/ledup_codec.py` | codec for both transports; `python3 bin/ledup_codec.py` is the self-test |
| `bin/tree_app.py` | web app: main page (buttons, daily schedule) and `/lab` |
| `bin/tree_core.py`, `bin/tree_lab.py`, `bin/tree_icon.py` | app logic, Lab notes store, app icon |
| `bin/tree_listen.py` | hear the stock app's presses and decode them |
| `bin/tree_schedule.py` | the schedule runner (`tick` every minute) |
| `settings/tree.json` | packets, command table, ident, style, hold time |
| `tests/` | standalone tests, no Bluetooth needed |
| `systemd/` | sample units |
| `state/`, `logs/` | created on first use, git-ignored |

State files: `state/tree.json` (power guess, A counter, last command), `state/tree.lock` (one send at a time), `state/schedule.json`,
`state/lab-notes.json`, and the kill switch `state/DISABLED` (an empty file; while it exists nothing is sent, dry runs included).

## Web app

```
python3 bin/tree_app.py                      # http://127.0.0.1:8772/
python3 bin/tree_app.py --check              # print what the page would show, and exit
```

The main page has a Power button (with a control to correct the on/off guess), one button per command in `settings/tree.json`, the last command
sent, and a **daily schedule**: an ON time, an OFF time and an enable switch, saved in `state/schedule.json`. ON can be "power, then the mode"
(default), "mode only" or "power only"; OFF sends power only if the guess says on. `bin/tree_schedule.py tick` does the sending: run it every
minute (see `systemd/tree-schedule.timer`, or a cron line). A time is sent once a day and never more than 30 minutes late; times are this
machine's clock.

**The app has no login and listens on `127.0.0.1` only.** Anyone who can reach its port can switch your tree and, through the Lab, send arbitrary
command numbers. Whether to make it reachable from anywhere else is your choice and your responsibility. Neutral examples:

* an ssh tunnel from the machine you are on: `ssh -L 8772:127.0.0.1:8772 user@host`, then open `http://127.0.0.1:8772/`;
* a reverse proxy (nginx, Caddy) in front of it that adds authentication and TLS;
* a private VPN or mesh network that only your own devices are on.

Do not bind it to a public address (`--host 0.0.0.0`) without one of those.

### Lab page (`/lab`)

All 256 command numbers, `00`-`FF`. Tap a number to send it (a switch at the top picks phone or published style). Pencil icon or long-press opens
a sheet to save a verdict (nothing, heard no effect, bright flash, new mode, same as a known mode, turns off, unsure), a note, and arg/param/B
values, and to send again. A number you pressed but did not note counts as **"heard, no effect"** (a faint flash only means the tree heard a
valid packet). Filters: all, untested, did something, unsure, nothing. **Listen 60 s** shows the presses heard from the stock app. Notes are in
`state/lab-notes.json`; export at `/lab/notes.txt` or `/lab/notes.json`. How to use it: [../docs/MAPPING-YOUR-TREE.md](../docs/MAPPING-YOUR-TREE.md).

## Listener

```
sudo python3 bin/tree_listen.py listen 60       # 5 to 300 seconds; press buttons in the stock app meanwhile
```

Uses a raw HCI extended scan with duplicate filtering **off** (the kernel's own scan drops the repeats the app sends): `hcitool cmd` sets the
scan parameters and enables the scan, `btmon` logs to a temp file under `state/` (deleted afterwards), and the scan is always switched off again.
It holds `state/tree.lock` so it never overlaps a send. It decodes both transports, keeps only packets with a good CRC, and prints the distinct ones
with time, form, count, command, A, B, arg, param and ident. Nothing is sent. Raw logs are never kept: they contain other people's devices.

## Permissions

`btmgmt`, `btmon` and `hcitool` need root. Run the tool as root, or let it call `sudo -n` (it never prompts; it fails instead). Nothing here
installs or assumes passwordless sudo. If you want it, one **option** for a machine only you use is a sudoers drop-in (edit with `visudo`):

```
# /etc/sudoers.d/ledup-tree     (replace youruser; check the paths with `command -v btmgmt`)
youruser ALL=(root) NOPASSWD: /usr/bin/btmgmt
```

That is enough for sending (`tree.py`, the schedule, the Lab's send buttons). Be aware `btmgmt` gives full control of the adapter. The listener
(and the Lab's **Listen** button) also uses `btmon`, `hcitool` and `timeout`; allowing `timeout` through sudo is effectively allowing any
command as root, so do not add it on a shared machine. Run the listener as root from a terminal instead.

## Adapter at boot

`systemd/tree-adapter.service` (a system unit, optional) powers the adapter with LE on when it appears. Or run `sudo btmgmt le on` and
`sudo btmgmt power on` yourself. If a send fails with "add-adv failed", the adapter is probably off or LE is off.

## Run as services

```
mkdir -p ~/.config/systemd/user
cp systemd/tree-app.service systemd/tree-schedule.service systemd/tree-schedule.timer ~/.config/systemd/user/
# edit the paths to where you cloned the repo, then:
systemctl --user daemon-reload
systemctl --user enable --now tree-app.service tree-schedule.timer
```

User units need the sudoers option above (or run the same units as root units instead).

## Tests

```
cd linux
for t in tests/test_*.py; do python3 "$t"; done
python3 bin/ledup_codec.py          # codec self-test
```

The tests stub Bluetooth, sudo and time; they never touch hardware and keep state in a temp folder. Separately, this folder was run from a fresh clone against a real tree (November 2026): `tree.py mode ...`, the web app's mode button and a Lab send each changed the tree's mode.

## Settings

`settings/tree.json`: `style`, `ident` (3 hex bytes, phone style), `instance` (the advertising instance number), `hold_seconds`, `commands` (name,
command byte, label, group, optional hint and `"unconfirmed": true`), `groups`, the 36 published packets under `power` and `modes`, and the app port.
