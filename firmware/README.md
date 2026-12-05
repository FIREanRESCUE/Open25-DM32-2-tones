<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

# Ready-to-flash firmware

`open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin` is the latest firmware file for
the stock Baofeng DM-32UV DMR CPS, version 1.45
([Baofeng_DM-32UV_CPS_v1.45.zip](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip)).
The firmware updater is under **Tools** in that program. Select this file there.

SHA-256: `8eee3c5d45bead6cf86048a73e4e37f639d719d06e7dacbad71cdf5606c9669e`

Size: 997,124 bytes

Built from the DM32-nxdn-p25 tree (RadioFoundry + scan patches where DMR
repeater operation works) with Open25 Fire page / Quick Call II ported on top.
Stock AMBE codec merged from Baofeng DM-32UV L01.048
(`DM32_L01_048_20250821.bin`, SHA-256
`fda860febfcf1a234eed7fa73272112891074aac83746e4f8dfe224a2a700f8f`).

Included in this image:

- DMR / P25 / NXDN / YSF / D-STAR from the nxdn-p25 integration base
- Zone / VFO scan dwell patches from that tree
- **Tools > Fire page** two-tone and long-tone receive alert, tone times,
  Selective-call channels, and QCII-aware scan dwell
- **Background zone scan**: screen and PTT stay on the selected channel while
  the receiver scans the rest of the zone
- Zone empty-channel dwell defaults to 25 ms (**Scan** menu → Zone scan speed)
- Open25 CPS `Q` protocol for Fire page tones (same as Classic)
- Absolute TX / split VFO behavior is not in this image (that lived on the
  Classic Open25 overlay only). Use a Classic build below if you need it.

## Classic Open25 images (previous)

`open25-classic-two-tone-2026-12-04-BFUV32.bin` — Classic overlay on upstream
Open25 / RadioFoundry (absolute TX + Fire page). SHA-256
`035d554f202388a55cbc7aa12ce8588eadba7c91ccd21e47c993f46fa4f84103`.

Earlier Classic builds remain in this folder for reference.

The full button sequence is in the main [README](../README.md#install-this-firmware).

Port notes: [vendor/dm32-nxdn-p25/FIRE_PAGE_PORT.md](../vendor/dm32-nxdn-p25/FIRE_PAGE_PORT.md).

Flasher v3 does not install this file. After a v3 write, Open25 CPS cannot read
the radio. Use the firmware updater under **Tools** in
[CPS v1.45](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip), then program the radio with
[Open25 CPS](../cps/README.md) while the radio is on normally.
