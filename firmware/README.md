<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

# Ready-to-flash firmware

`open25-classic-two-tone-2026-12-04-BFUV32.bin` is the latest firmware file for
the stock Baofeng DM-32UV DMR CPS, version 1.45
([Baofeng_DM-32UV_CPS_v1.45.zip](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip)).
The firmware updater is under **Tools** in that program. Select this file there.

SHA-256: `035d554f202388a55cbc7aa12ce8588eadba7c91ccd21e47c993f46fa4f84103`

Size: 997,124 bytes

Changes since `open25-classic-two-tone-2026-12-03-BFUV32.bin`:

- Transmit on the TX frequency the user sets. A split VFO no longer carries a
  repeater offset when RX moves; only a simplex VFO (TX equal to RX) follows RX.
- The VFO TX quick tile steps the TX by the VFO step (Up/Down) and shows Split
  or Off. Home shows the absolute TX frequency.

Changes in `open25-classic-two-tone-2026-12-03-BFUV32.bin` (still included):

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
