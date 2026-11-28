# Mapping your own LEDUP tree

The numbers in [PROTOCOL.md](PROTOCOL.md) come from one tree and one phone. A different LEDUP model may use different command numbers or
different ident bytes. The reliable way to find yours is to **listen to the stock app while you press its buttons**, not to guess.

The listener works for iPhone and Android phones. It sends nothing.

## 0. Check the adapter

You need a Linux machine with BlueZ's `btmgmt`, `btmon` and `hcitool` and a Bluetooth LE adapter, and root (or the `sudo` setup in
[linux/README.md](../linux/README.md)).

```
sudo btmgmt info        # shows the adapter and its "current settings"
sudo btmgmt le on
sudo btmgmt power on
```

`btmgmt info` should list `powered` and `le` among the current settings. If `btmgmt` hangs with no output when started from a script or service
rather than a terminal, it wants a pseudo-terminal: the tool already handles that, and by hand you can use `script -qec "btmgmt info" /dev/null`.
You do not need `bluetooth.service` running; `btmgmt` talks to the kernel directly.

## 1. Listen while you press each button

Put the phone near the machine. Run the listener for a minute or two:

```
cd linux
sudo python3 bin/tree_listen.py listen 90
```

(or open the web app's Lab page and tap **Listen 60 s**, see [linux/README.md](../linux/README.md)). While it runs, press the stock app's buttons
**one at a time with a pause of a few seconds between presses, in a known order**, and write the order down. Press each button more than
once if you like; repeats are shown as a count.

It prints each distinct packet it heard with a good CRC: the time, the form (`phone` = the iPhone list-of-UUIDs form, `android` = manufacturer
data), the count, the command byte, and A, B, arg, param and ident. Match your written order against the times to name each command:

```
heard 3 distinct packets
20:00:03  phone  x5   cmd aa  A 37  B 01  arg ff  param 08  ident 000000
...
```

Notes:

* **ident**: if yours is not `000000`, put it in `linux/settings/tree.json` as `"ident": "xxxxxx"`. Phone style copies it into every packet.
* **A** should go up by one per press on an iPhone. If it does not, say so in your report.
* **B** is usually `01`. If it changes, write down which presses came before; it may be state the app carries (see PROTOCOL.md).
* Packets with a bad CRC are dropped. If you hear nothing, check that the adapter is on, the phone is close, and the tree is not being
  controlled by something else nearby.
* Other devices advertise too; only packets with the LEDUP prefix and a good CRC are shown, but do not share raw scan logs, which can contain
  your neighbours' device names and addresses.

## 2. Put your map in settings/tree.json

Edit the `commands` table. Each key becomes a button; `cmd` is the command byte in hex:

```json
"commands": {
  "power":  {"cmd": "10", "label": "Power", "group": "power"},
  "steady": {"cmd": "16", "label": "Steady", "group": "main"}
}
```

Rename, delete or add entries to match what you heard. Restart the web app (or just reload the page: settings are read on each request).
Test one with `python3 bin/tree.py --dry-run mode steady` (prints the `btmgmt` commands, sends nothing), then without `--dry-run`.

## 3. Sweep the other command numbers with the Lab

Start the web app and open `/lab`. It shows all 256 command numbers, `00` to `FF`. Tap one to send it (phone style by default; the switch at the
top changes it to published style). Watch the tree after each tap.

**Reading the faint flash.** The tree gives a faint flash for *every* well-formed packet it receives, including numbers that do nothing else. So:

* a faint flash and nothing else = the packet arrived; the number has no visible effect (or does something you cannot see yet);
* no flash at all = the packet was not received or not accepted (try again, move closer, or try the other style);
* a bright flash, a colour or pattern change, or the tree switching off = the number does something. Note what.

In the Lab, tap the pencil (or long-press a number) to record a verdict and a note and to resend with a different `arg`, `param` or `B`. A number you
have pressed but not noted counts as "heard, no effect". Filters at the top show untested numbers or only the ones that did something. The
notes are kept in `linux/state/lab-notes.json`.

**Export.** Open `/lab/notes.txt` (or `/lab/notes.json`) in the browser, or run `curl http://127.0.0.1:8772/lab/notes.txt`.

Take it slowly: send one number at a time and wait for the effect. A sweep of 256 numbers at about 3 seconds each takes 15 minutes or more.

## 4. What to send back

Open an issue or a pull request on this repository with:

* your tree's **model** (the name on the box or the app, the number of buttons, the app's name);
* the **decoded packets** from the listener (the lines it printed: command, A, B, arg, param, ident), not raw logs;
* the **notes export** from the Lab;
* which buttons did what, and which style (phone or published) was needed for each.

Ident bytes and command bytes are fine to share. Do not share Bluetooth addresses, device names from scans or raw capture files.

## Safety

* This is **one-way radio to your own tree**. Nothing is paired and nothing is read back; the tree cannot tell you what it did.
* **Power is a toggle.** The tool keeps a guess of on/off and can be wrong. The web app has a control to correct the guess.
* **A timer command may switch the tree off later** (or on). Send timer-like numbers when you can wait and watch, and send power to fix the state.
* Only send to a tree that is yours. Advertisements reach everything in radio range, so a neighbour with the same model could react to
  yours (and yours to theirs, if the ident bytes match).
* Create `linux/state/DISABLED` (an empty file) to stop every send at once; delete it to resume.
