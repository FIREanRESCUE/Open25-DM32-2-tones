<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

# Ready-to-flash firmware

`open25-classic-two-tone-2026-11-30-BFUV32.bin` is the firmware file for the
stock Baofeng DM-32UV CPS. In that program choose **Tools → Firmware Upgrade**
(some copies say **Firmware Update**) and select this file, the same way you
upgrade a stock Baofeng `.bin`.

SHA-256: `f645978939a102edd38de6b2dc379e5c718d35eac00dbec9dea2829e0f6e2ab5`

Size: 997,124 bytes

The same file is attached to the
[30 Nov 2026 release](https://github.com/FIREanRESCUE/Open25-DM32-2-tones/releases/tag/two-tone-2026-11-30).
The full button sequence is in the main [README](../README.md#install-this-firmware).

Flasher v3 does not install this file. After a v3 write, Open25 CPS cannot read
the radio. Use the stock CPS firmware upgrade, then program the radio with
[Open25 CPS](../cps/README.md) while the radio is on normally.
