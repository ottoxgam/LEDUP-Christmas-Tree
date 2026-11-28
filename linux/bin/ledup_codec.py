#!/usr/bin/env python3
"""LEDUP Christmas-tree remote: decode / encode the BLE advertisement.

Python 3.9 compatible, standard library only.  Own code; protocol facts derived from the 36 packets
published by ottoxgam (kept in settings/tree.json) and from the *facts* (whitening LFSR, CRC flavour)
documented by NicoIIT/ha-ble-adv (MIT).  No code was copied; see docs/PROTOCOL.md.

    python3 ledup_codec.py                 self-test
    python3 ledup_codec.py decode HEX      decode one advertisement (16, 20 or 23 bytes, hex)

Advertisement (23 bytes as in the capture):
    02 01 02 | 13 FF | F0 FF | 16 bytes "payload"
`btmgmt add-adv -d` wants everything after the 3 flag bytes: 20 bytes
    13 FF F0 FF <16 bytes>

payload = whiten(seed 0x76, plain16)       (XOR with an LFSR key stream)
plain16:
    [0]      a2        fixed
    [1:3]    1f 5a     fixed (device / remote id?)
    [3]      08        fixed
    [4]      00        fixed
    [5]      5a        fixed
    [6:9]    ident: ff ff ff in the published Android captures, 00 00 00 on the iPhone that was listened to
    [9]      A         the phone app: a counter that goes up by one per press; the published
                       captures: random-looking, with B = A - K(CMD)
    [10]     08        fixed in every capture ("param"?)
    [11]     CMD       10 power, 16 steady WW, 13 steady MLT, 0c twinkle WW,
                       19 slow fade WW, 14 slow fade MLT
    [12]     ff        fixed in every capture ("argument"?)
    [13]     B         phone: 01 for every button except Dimmer (one higher per Dimmer press); published: A - K(CMD)
    [14:16]  CRC16 little endian over plain16[0:14]
             (CCITT poly 0x1021 on bit-reversed bytes, init 0x838F,
              result bit-reversed)

Two transports carry the same 16 plaintext bytes (found by listening to the iPhone app):
    Android / published: manufacturer data 0xFFF0, whitened with seed 0x76 (the 20 bytes above)
    iPhone app:          list of 16-bit service UUIDs: 02 01 1a | 1b 03 | 16 whitened bytes | 10 11 ... 19,
                         whitened with the same LFSR, seed 0x0b, after skipping 7 key-stream bytes
"""
import sys
from binascii import crc_hqx

WHITEN_SEED = 0x76
CRC_SEED = 0x838F
FLAGS = bytes([0x02, 0x01, 0x02])
AD_HEAD = bytes([0x13, 0xFF, 0xF0, 0xFF])
PREFIX_HEAD = bytes([0xA2, 0x1F, 0x5A, 0x08, 0x00, 0x5A])
IDENT_PUBLISHED = bytes([0xFF, 0xFF, 0xFF])
IDENT_PHONE = bytes([0x00, 0x00, 0x00])
FIXED_PREFIX = PREFIX_HEAD + IDENT_PUBLISHED
IOS_SEED = 0x0B
IOS_SKIP = 7
IOS_HEAD = bytes([0x02, 0x01, 0x1A, 0x1B, 0x03])
IOS_PAD = bytes(range(0x10, 0x1A))

# decoded command byte (plain16[11]) -> name
COMMANDS = {
    0x10: "power",
    0x16: "steady_ww",
    0x13: "steady_mlt",
    0x0C: "twinkle_ww",
    0x19: "slow_fade_ww",
    0x14: "slow_fade_mlt",
}
NAME_TO_CODE = {v: k for k, v in COMMANDS.items()}
# A - B for each known command (B = plain16[13], A = plain16[9]); the rule
# behind these six numbers is NOT yet known.
K_TABLE = {0x10: 0x01, 0x16: 0x57, 0x13: 0xBF, 0x0C: 0x07, 0x19: 0x2C, 0x14: 0x47}
# on-air (whitened) command byte, as in the YAML comments
RAW_CMD = {0x10: 0xA8, 0x16: 0xAE, 0x13: 0xAB, 0x0C: 0xB4, 0x19: 0xA1, 0x14: 0xAC}


def _rb(x):
    return int("{:08b}".format(x)[::-1], 2)


def _r16(x):
    return int("{:016b}".format(x)[::-1], 2)


def whiten(buf, seed=WHITEN_SEED):
    """XOR with the 7-bit LFSR (x^7+x^4+1 style) key stream; self-inverse."""
    out = bytearray()
    r = seed
    for v in buf:
        b = 0
        for j in range(8):
            r <<= 1
            if r & 0x80:
                r ^= 0x11
                b |= 1 << j
            r &= 0x7F
        out.append(v ^ b)
    return bytes(out)


def whiten_ios(buf):
    """The iPhone form's whitening: the same LFSR, seed 0x0b, the first 7 key-stream bytes skipped; self-inverse."""
    return whiten(bytes(IOS_SKIP) + bytes(buf), IOS_SEED)[IOS_SKIP:]


def crc16(data, seed=CRC_SEED):
    rev = bytes(_rb(x) for x in data)
    return _r16(crc_hqx(rev, seed))


def _cmd_code(command):
    if isinstance(command, str):
        return NAME_TO_CODE[command] if command in NAME_TO_CODE else int(command, 0)
    return int(command)


def decode(packet_hex):
    """Decode a 23-byte (with flags) or 20-byte (btmgmt form) or 16-byte payload hex string."""
    b = bytes.fromhex(packet_hex.replace(" ", "").replace("0x", ""))
    if len(b) == 23 and b[:3] == FLAGS:
        b = b[3:]
    if len(b) == 20 and b[:4] == AD_HEAD:
        b = b[4:]
    if len(b) != 16:
        raise ValueError("expected 16-byte payload (or 20/23-byte advertisement), got %d" % len(b))
    p = whiten(b)
    crc_ok = crc16(p[:14]) == int.from_bytes(p[14:16], "little")
    cmd = p[11]
    return {
        "payload_hex": b.hex(),
        "plain_hex": p.hex(),
        "crc_ok": crc_ok,
        "prefix_ok": p[:6] == PREFIX_HEAD and p[6:9] in (IDENT_PUBLISHED, IDENT_PHONE),
        "ident": p[6:9].hex(),
        "command": cmd,
        "command_name": COMMANDS.get(cmd, "unknown"),
        "raw_command_byte": b[11],
        "param": p[10],          # 0x08 in all captures
        "arg": p[12],            # 0xff in all captures
        "A": p[9],
        "B": p[13],
        "K": (p[9] - p[13]) & 0xFF,
        "k_matches_table": K_TABLE.get(cmd) == (p[9] - p[13]) & 0xFF,
        "crc": int.from_bytes(p[14:16], "little"),
    }


def decode_plain(p, raw=b""):
    """The decode() fields for 16 already de-whitened bytes."""
    crc_ok = crc16(p[:14]) == int.from_bytes(p[14:16], "little")
    cmd = p[11]
    return {
        "payload_hex": bytes(raw).hex(), "plain_hex": p.hex(), "crc_ok": crc_ok,
        "prefix_ok": p[:6] == PREFIX_HEAD and p[6:9] in (IDENT_PUBLISHED, IDENT_PHONE),
        "ident": p[6:9].hex(), "command": cmd, "command_name": COMMANDS.get(cmd, "unknown"),
        "param": p[10], "arg": p[12], "A": p[9], "B": p[13],
    }


def decode_ios(adv_hex):
    """Decode the iPhone form: a whole advertisement (02 01 1a 1b 03 + 16 bytes + padding), or just the 16 whitened bytes."""
    b = bytes.fromhex(adv_hex.replace(" ", "").replace("0x", ""))
    if b[:5] == IOS_HEAD:
        b = b[5:21]
    if len(b) != 16:
        raise ValueError("expected an iPhone-form advertisement or 16 bytes, got %d" % len(b))
    return decode_plain(whiten_ios(b), b)


def plain(cmd, A, B, arg=0xFF, param=0x08, ident=IDENT_PHONE):
    """The 16 plaintext bytes with their CRC."""
    p = PREFIX_HEAD + bytes(ident) + bytes([A & 0xFF, param & 0xFF, cmd & 0xFF, arg & 0xFF, B & 0xFF])
    return p + crc16(p).to_bytes(2, "little")


def encode_ios(command, A, B=0x01, arg=0xFF, param=0x08, ident=IDENT_PHONE):
    """The iPhone-form advertisement (31 bytes, hex), for tests and for comparing with captures."""
    return (IOS_HEAD + whiten_ios(plain(_cmd_code(command), A, B, arg, param, ident)) + IOS_PAD).hex()


def encode(command, arg=0xFF, counter=0, param=0x08, B=None, k=None, with_flags=False, ident=IDENT_PUBLISHED):
    """Build the advertisement.

    command  name from COMMANDS or a decoded command byte (0x10 ...)
    arg      plain16[12]  (0xff in every capture)
    counter  plain16[9] (A).  Captured values are random-ish 0x00..0xff, group
             dependent; any value is accepted by the codec (receiver behaviour untested).
    param    plain16[10]  (0x08 in every capture)
    ident    plain16[6:9]: ff ff ff (published, default) or 00 00 00 (the iPhone app)
    B        explicit plain16[13]; else A - k mod 256
    k        explicit offset for commands NOT in K_TABLE (unknown rule!)
    Returns the 20-byte hex for `btmgmt add-adv -d` (23 bytes with flags if with_flags).
    """
    cmd = _cmd_code(command)
    if B is None:
        if k is None:
            if cmd not in K_TABLE:
                raise ValueError("K(cmd) unknown for 0x%02x: pass B= or k=" % cmd)
            k = K_TABLE[cmd]
        B = (counter - k) & 0xFF
    p = plain(cmd, counter, B, arg, param, ident)
    out = AD_HEAD + whiten(p)
    return (FLAGS + out if with_flags else out).hex()


def _load_captures(path):
    """The 36 published packets (20-byte hex, no flags) from settings/tree.json: power plus five modes, six variants each."""
    import json
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    caps = list(d["power"])
    for table in d["modes"].values():
        caps.extend(table)
    return caps


def selftest(path=None):
    import os
    path = path or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "settings", "tree.json")
    caps = _load_captures(path)
    assert len(caps) == 36, len(caps)
    for i, c in enumerate(caps):
        d = decode(c)
        assert d["crc_ok"] and d["prefix_ok"], (i, d)
        assert d["param"] == 0x08 and d["arg"] == 0xFF, (i, d)
        assert d["k_matches_table"], (i, d)
        assert d["command"] in COMMANDS, (i, d)
        # re-encode with the table rule (no stored B), and with B passed explicitly
        assert encode(d["command"], d["arg"], d["A"], d["param"]) == c, (i, d)
        assert encode(d["command"], d["arg"], d["A"], d["param"], B=d["B"]) == c, (i, d)
    names = sorted({decode(c)["command_name"] for c in caps})
    print("self-test OK: 36/36 packets decode (CRC ok) and re-encode byte-for-byte;",
          "commands:", ", ".join(names))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "decode":
        import json
        print(json.dumps(decode(sys.argv[2]), indent=1))
    else:
        selftest(sys.argv[1] if len(sys.argv) > 1 else None)
