# LEDUP Christmas-tree remote: the radio protocol

What follows was worked out in November 2026 from published captures and from listening to a phone running the stock app. Nothing is
official: no vendor documentation was used. Where a statement rests on one tree and one phone, it says so. The reference implementation is
[`linux/bin/ledup_codec.py`](../linux/bin/ledup_codec.py); `python3 linux/bin/ledup_codec.py` runs a self-test that decodes and re-encodes all 36
published packets byte for byte.

The remote is one-way: the app (or the sketch in this repo) broadcasts Bluetooth LE advertisements and the tree listens. There is no pairing,
no connection and no reply.

## 1. Two transports, one payload

Every command is a 16-byte plaintext (section 2). It reaches the tree inside a Bluetooth LE advertisement in one of two forms.

### Android / published form (manufacturer data)

| bytes | value | meaning |
|---|---|---|
| 0-2 | `02 01 02` | AD flags (BlueZ's `btmgmt add-adv -g` adds these itself) |
| 3 | `13` | AD length (19) |
| 4 | `ff` | AD type: manufacturer specific data |
| 5-6 | `f0 ff` | company id `0xFFF0`, little endian |
| 7-22 | 16 bytes | the plaintext, whitened with **seed `0x76`** |

The 23 bytes are what the sketch in `ledup_bridge.yaml` sends; the Linux tool passes the 20 bytes after the flags to `btmgmt`.

### iPhone form (a list of 16-bit service UUIDs)

| bytes | value | meaning |
|---|---|---|
| 0-2 | `02 01 1a` | AD flags |
| 3-4 | `1b 03` | AD length (27), type `03`: complete list of 16-bit service UUIDs |
| 5-20 | 16 bytes | the plaintext, whitened with **seed `0x0b` after skipping the first 7 key-stream bytes** |
| 21-30 | `10 11 12 13 14 15 16 17 18 19` | padding (the "UUIDs" carry the data; the last bytes are a fixed ramp) |

The 26 bytes after the type form 13 little-endian "UUIDs". Whether the tree accepts this form from a non-Apple sender was not tested: the Linux
tool only listens for it and sends the Android form, which the tree accepted.

### Whitening

Both forms XOR the plaintext with a key stream from a 7-bit linear-feedback shift register (taps x^7 + x^4 + 1). Per byte, shift the register
8 times; each time the top bit (bit 7) is set, XOR the register with `0x11` and set that bit of the key byte. Mask the register to 7 bits.
Encoding and decoding are the same operation.

```
state = seed
for each byte v:
    k = 0
    for j in 0..7:
        state <<= 1
        if state & 0x80:
            state ^= 0x11
            k |= 1 << j
        state &= 0x7f
    out.append(v ^ k)
```

Android form: seed `0x76`, start at the first plaintext byte. iPhone form: seed `0x0b`; run 7 zero bytes through first and discard those 7 key
bytes, then whiten the plaintext.

Worked example (a Demo press, command `aa`, A `37`, B `01`, ident `00 00 00`), plaintext
`a2 1f 5a 08 00 5a 00 00 00 37 08 aa ff 01 88 dd`:

```
Android form, after the flags:  13 ff f0 ff 6d b6 43 64 5d 16 04 92 e5 2a f6 12 ae fb a2 69
iPhone form, whole advertisement: 02 01 1a 1b 03 f9 08 49 89 64 23 87 3f 6e a3 b6 a0 12 38 bd 5e 10 11 12 13 14 15 16 17 18 19
```

## 2. The 16-byte plaintext

| byte | name | value | notes |
|---|---|---|---|
| 0 | | `a2` | fixed in every capture |
| 1-2 | | `1f 5a` | fixed; probably a device/remote id (never varied in anything seen) |
| 3 | | `08` | fixed |
| 4 | | `00` | fixed |
| 5 | | `5a` | fixed |
| 6-8 | **ident** | `ff ff ff` or `00 00 00` | `ff ff ff` in all 36 published Android captures; `00 00 00` from the one iPhone that was listened to. May identify the remote or the tree model; unknown |
| 9 | **A** | counter | iPhone: goes up by one per press (the app restarted at `02` once). Published captures: random-looking values, spread within a command |
| 10 | param | `08` | in every capture |
| 11 | **command** | see section 4 | |
| 12 | arg | `ff` | in every capture; no capture shows it varying |
| 13 | **B** | usually `01` on the iPhone | see below |
| 14-15 | CRC | little endian | over bytes 0-13 |

### B

* **Published Android captures:** `B = A - K(command) mod 256`, with K = `01` (power), `57` (steady warm white), `bf` (steady multicolor), `07`
  (twinkle warm white), `2c` (slow fade warm white), `47` (slow fade multicolor). The rule behind those six numbers is not known, so this only helps
  for those six commands.
* **iPhone:** `01` for every button except Dimmer. A Dimmer packet carries a count of Dimmer presses: six presses in a row in a freshly
  started app were heard as A `02` to `07` with B `01` to `06`, one higher each press, and after many earlier presses and holds single
  Dimmer packets carried `0x24` and `0x36`. Separately, in one listening session B went from `01` to `02` after a second Timer press and
  stayed `02` on the command after it; after the app was restarted it was `01` again with A back at `02`. So B looks like state the app
  carries (a Dimmer press count, a Timer step), not a constant. What the tree does with it is not known: on the tree these notes come
  from, the Dimmer has no visible effect at any count.

### CRC

Take plaintext bytes 0-13. Reverse the bit order inside each byte. Run CRC-16/CCITT over them (polynomial `0x1021`, no reflection, **initial value
`0x838F`**, no final XOR); in Python that is `binascii.crc_hqx(data, 0x838F)`. Reverse all 16 bits of the result and store it low byte first
at bytes 14-15. This verified on all 36 published packets and on every packet heard from the iPhone.

## 3. Repeats

An app press is repeated on air for a few seconds (three to six copies were heard per press). The tree appears to ignore a packet identical to
the one it last saw, which is why the published table has six variants per command and why the iPhone changes A on every press. The Linux tool
increments A on every send.

## 4. Command table (stock app, one tree)

Heard from the stock iPhone app, one button at a time:

| button | command | notes |
|---|---|---|
| Demo | `aa` | |
| Dimmer | `11` | see observations: no visible dimming on this tree |
| Timer | `0e` | hours not mapped |
| Steady WW (warm white) | `16` | |
| Steady MLT (multicolor) | `13` | |
| Twinkle WW | `0c` | |
| Slow Fade WW | `19` | |
| Slow Fade MLT | `14` | |
| Slow Color Variable | `0a` | |
| Fast Flip | `18` | |
| Slow Flip | `06` | |
| Slow Fade | `07` | |
| Power | `10` | taken from the published captures; not pressed in the listening session. A toggle |

The other 243 command numbers were not seen from the app. Your model may use a different map: see [MAPPING-YOUR-TREE.md](MAPPING-YOUR-TREE.md).

## 5. What was observed on one tree

* **Every well-formed packet makes the tree give a faint flash.** This includes command numbers that do nothing else, so the flash means
  "packet received and parsed" (the CRC was good), not "command understood". An acknowledgement, not a command.
* **Fast Flip (`18`) and Slow Flip (`06`) only worked when the packet copied the phone's style**: ident `00 00 00`, a counter in A, B `01`. In the
  published style (ident `ff ff ff`, A random, B = A) with a wrong B they were ignored, while several other commands (the published power and modes, `0a` and `07`)
  worked in both styles. So the tree is sensitive to some of these fields for some commands. Which field matters (ident, B, or A)
  was not isolated.
* **The Dimmer button only produces the faint flash** on this tree, also in the stock app. This model appears not to dim.
* **Timer** (`0e`): the tree flashes; the stock timer's hours are not mapped, and a timer command may switch the tree off later.
* **Power** is a toggle and the tree reports nothing back, so any "on/off" state held by a remote is a guess.

## 6. Unknown

* The rule for B in the published style (the K table), and what B means on the iPhone beyond "usually `01`".
* What bytes 1-2, 10 and 12 do (they never varied), and whether any command uses `arg`.
* Whether the ident bytes select a tree or a remote, and whether a second tree needs its own.
* The Timer's hours, and what the Dimmer does on a model that dims.
* Everything about command numbers not seen from the stock app.
* Whether the tree accepts the iPhone transport from a non-Apple radio.
* Whether other models use the same whitening seeds and CRC (the family looks shared; the details here are from one tree).

## Sources and licences

Protocol **facts** only; no code was copied from any of them.

* **ottoxgam/LEDUP-Christmas-Tree** (this repository's original author): the 36 published Android packets in `ledup_bridge.yaml`, which this
  work started from. The repository had no licence when this was written; only the data (the packet bytes) was used, and `ledup_bridge.yaml` is
  not modified.
* **NicoIIT/ha-ble-adv** (MIT licence): documents the family this tree belongs to: the `F0 FF 6D B6 43` header, the 7-bit LFSR whitening with
  `0x11` feedback, and the "bit-reversed CCITT, bit-reversed result, little endian" CRC scheme. The seeds, CRC initial value, field layout and
  command numbers here are different and were found independently.
* Everything else is from listening to the stock app on one phone and trying packets on one tree.
