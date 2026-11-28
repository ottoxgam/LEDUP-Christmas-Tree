# LEDUP Christmas tree

Control for LEDUP Bluetooth LE Christmas trees. They are driven by a phone app with one-way Bluetooth LE advertisements (no pairing, no reply).

This repository has two parts.

## 1. ESPHome sketch: `ledup_bridge.yaml`

The original work of [ottoxgam](https://github.com/ottoxgam/LEDUP-Christmas-Tree): an ESPHome configuration that replays captured
advertisements from an ESP32 (power and five modes). **That file is the original author's. It is not modified here and the licences below do
not cover it.**

## 2. Linux remote, protocol notes and a mapping Lab (added in this branch)

* [`linux/`](linux/): a standard-library Python 3.9+ tool for any Linux machine with BlueZ and a Bluetooth LE adapter: a sender CLI (power, modes by
  name, any raw command number, dry run), a codec for both radio transports, a small web app with buttons and a daily schedule, a **Lab** page to try
  all 256 command numbers and keep notes, a listener that hears the stock phone app's button presses and decodes them, a schedule runner, tests, and
  sample systemd units. See [linux/README.md](linux/README.md).
* [`docs/PROTOCOL.md`](docs/PROTOCOL.md): the decoded packet format, the stock app's button map, and what was observed (and is still unknown).
* [`docs/MAPPING-YOUR-TREE.md`](docs/MAPPING-YOUR-TREE.md): how to map a *different* LEDUP model by listening to its app, and what to send back here.
* [`docs/HOW-IT-WAS-BUILT.md`](docs/HOW-IT-WAS-BUILT.md): a short account, mistakes included.

Quick look (Linux, BlueZ, root for the Bluetooth tools):

```
cd linux
python3 bin/ledup_codec.py                 # self-test: decodes the 36 published packets
python3 bin/tree.py --dry-run power        # shows what would be sent
```

The new tools were built and checked against one tree and one iPhone. As packaged here, from a fresh clone on a Linux laptop with BlueZ, a send from each part (the command line, the web app and the Lab) changed that tree's mode, and the listener ran. Other models may differ; that is what the mapping guide is for.

## Licences

* `linux/`, `docs/` and this README: MIT, see [linux/LICENSE-MIT](linux/LICENSE-MIT). That licence applies **only** to the files added in this
  branch.
* `ledup_bridge.yaml`: the original author's, **not** covered by that licence. This repository had no licence file when these additions were
  written; only the packet data (bytes) was used as a source of protocol facts.
* Protocol facts were also informed by [NicoIIT/ha-ble-adv](https://github.com/NicoIIT/ha-ble-adv) (MIT); no code was copied from it. Details in
  [docs/PROTOCOL.md](docs/PROTOCOL.md).

Not affiliated with the maker of the trees or their app. Use at your own risk, on your own tree.
