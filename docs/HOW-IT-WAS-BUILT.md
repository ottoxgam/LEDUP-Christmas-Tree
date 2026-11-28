# How it was built

A short, honest account of how the Linux tool and these notes came about, in November 2026, including the wrong turns.

1. **Started from the published packets.** The sketch in `ledup_bridge.yaml` contains 36 captured advertisements: power and five modes,
   six variants each. They were the only data at the start.
2. **Confirmed them from Linux.** Sending those exact bytes with BlueZ (`btmgmt add-adv`) from a normal Linux machine made the tree react, so
   the sketch's idea holds without an ESP32. Along the way: `btmgmt` hangs without a pseudo-terminal when not run from a terminal, the adapter
   has to be powered with LE enabled first, and it needs root.
3. **Decoded the format.** The payload turned out to be whitened with a 7-bit shift register and protected by a CRC. The related
   ha-ble-adv project documents the same family of devices, which pointed to the right kind of whitening and CRC; the seed, the CRC start value
   and the field layout were then found by fitting them to the 36 packets until every one decoded with a valid CRC and re-encoded byte for byte.
   One byte (B) followed a rule that only worked for the six known commands.
4. **Guessed codes one at a time, and got misled.** To find the rest of the buttons, command numbers were sent one by one in the published
   style and the tree was watched. Two effects were mislabelled this way: `0a` and `07` looked like a quick flip and a slow flip but were
   other buttons (Slow Color Variable and Slow Fade) once the real map was known. And the **faint flash** the tree gives for any valid packet
   was taken for a dimmer; it only means "packet received".
5. **Listened to the phone and got the real map.** Instead of guessing, the Linux machine was set to listen with a raw HCI scan that keeps
   duplicate advertisements (the kernel's own scan drops the repeats the app sends) while the stock iPhone app's buttons were pressed one by one.
   That gave the twelve button codes, the ident bytes (`00 00 00` on that phone), the per-press counter A, and the second transport (a list of
   16-bit service UUIDs with its own whitening seed). It also showed that the phone's packets differ from the published ones, and copying the phone's
   style was what made Fast Flip and Slow Flip work.
6. **Built the Lab so mapping is done by pressing buttons, not guessing.** The Lab page lists all 256 command numbers with notes, treats
   presses with no note as "heard, no effect", and has a Listen button that shows what the stock app sends. Someone with a different model can
   now press their own buttons, read their own map and sweep the rest, then send the results back (see [MAPPING-YOUR-TREE.md](MAPPING-YOUR-TREE.md)).

Things that are still not understood are listed at the end of [PROTOCOL.md](PROTOCOL.md).
