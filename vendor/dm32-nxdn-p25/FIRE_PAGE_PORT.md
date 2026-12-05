<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

# Fire page / QCII port onto DM32-nxdn-p25

Base tree: [donttellmeimcute/DM32-nxdn-p25](https://github.com/donttellmeimcute/DM32-nxdn-p25)
(RadioFoundry `e89121e9` + `integration/current`). DMR repeater wake/reply works in
that tree. This fork ports Open25 **Tools > Fire page** (Quick Call II) onto it.

Zone / VFO / digital scan dwell already lives in that tree's
`integration/current/*scan*.patch` set. The unique port is QCII two-tone decode,
tone times, Selective-call channel flag, FM audio tap, `BEEP_PAGE`, and
QCII-aware scan dwell.

## Ready-to-flash image

[`firmware/open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin`](../../firmware/open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin)

- Stock AMBE codec merged from Baofeng `DM32_L01_048_20250821.bin`
  (SHA-256 `fda860febfcf1a234eed7fa73272112891074aac83746e4f8dfe224a2a700f8f`)
- Wrapped as `BFUV32-V2` for CPS v1.45 Tools → firmware updater

## Rebuild

```sh
# Prepare RadioFoundry + integration/current (from the nxdn-p25 tree)
python3 tools/build_current.py --cross csky-elf- --jobs 8

# Apply docs/nxdn-p25-qcii-fire-page.patch onto build/current, then:
cd build/current
make -j8 BOARD=dm32 CROSS=csky-elf- CONFIG_QCII=y \
  CONFIG_ZONE_SHARE=n CONFIG_NET_HTTP=n CONFIG_SFR=n \
  CONFIG_MONITOR_SCAN=n CONFIG_CW=n CONFIG_SATELLITE_TLE=n \
  all stack-check

python3 tools/hrc7000_codec.py --board dm32 \
  --stock /path/to/DM32_L01_048_20250821.bin \
  --image build/dm32/rfoundry_dm32.bin \
  -o build/dm32/rfoundry_dm32_codec.bin
python3 tools/serial_loader.py --model dm32 build/dm32/rfoundry_dm32_codec.bin \
  --wrap build/dm32/open25-nxdn-p25-qcii-BFUV32.bin
```

The patch against a prepared `build/current` (pre-QCII) is
[`docs/nxdn-p25-qcii-fire-page.patch`](../../docs/nxdn-p25-qcii-fire-page.patch).

## Ported surfaces

| Area | Change |
|------|--------|
| `core/radio/qcii.c` / `.h` | Decoder, slots, tone times, audio bind |
| `core/radio/radio_sm.c` | `page_init` / `page_service` / `page_stop`, scan pause on `qcii_busy` |
| `core/ui/ui_menus.c` / `ui_nav.h` | Tools → Fire page, `SCR_PAGE` |
| `core/settings/*` | `qcii_*` fields (`settings_t` size 524) |
| `core/codeplug/*` | Selective-call channel flag |
| `core/radio/beep.*` | `BEEP_PAGE` |
| `platform/hrc7000/fm_rx_audio.*` | Shared APRS + QCII tap ring |
| `platform/hrc7000/dmr_glue.c` | `qcii_fm_bind()` at modem init |
| `boards/dm32/radio_dm32.c` | `page_listen` keeps FM on the modem while decoding |
| `core/cps/cps_openfw.c` | Open25 CPS `Q` read/write for Fire page tones |
| `core/radio/radio_sm.c` | Background zone scan (`scan_home`): UI/PTT stay on selected channel |
| `config/features.mk` / `core/config.h` | `CONFIG_QCII` (defaults with FM) |
