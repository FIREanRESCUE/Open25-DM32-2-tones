<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

# Ready-to-flash firmware

`open25-classic-two-tone-2026-12-03-BFUV32.bin` is the latest firmware file for
the stock Baofeng DM-32UV DMR CPS, version 1.45
([Baofeng_DM-32UV_CPS_v1.45.zip](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip)).
The firmware updater is under **Tools** in that program. Select this file there.

SHA-256: `fdd92f6549dc8fcfd9f4d749fb9e3b0c18995bfbb4191faf7482dfd7b1d0c302`

Size: 997,124 bytes

Changes since `open25-classic-two-tone-2026-11-30-BFUV32.bin`:

- Release the HR_C7000 FM audio tap before leaving FM (fixing DMR / P25 / NXDN
  RX/TX and FM PTT when Fire page is enabled).
- Keep carrier squelch active during the 45-second post-page hold while bypassing
  PL/DCS and Selective Call, eliminating open-squelch static between
  transmissions.
- Play the Fire page alert tone even when UI beep level is set to 0.
- Improve real-world two-tone decoding with a 60% tone-energy ratio and
  single-block (128 ms) flutter tolerance.
- Add **Tools > Fire page > Tone times** to adjust minimum Tone A (0.3–3.0 s),
  Tone B (0.5–5.0 s), and Long tone (2.0–10.0 s) durations directly on the radio.

The full button sequence is in the main [README](../README.md#install-this-firmware).

Flasher v3 does not install this file. After a v3 write, Open25 CPS cannot read
the radio. Use the firmware updater under **Tools** in
[CPS v1.45](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip), then program the radio with
[Open25 CPS](../cps/README.md) while the radio is on normally.
