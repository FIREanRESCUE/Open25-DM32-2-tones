<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

<p align="center">
  <img src="images/open25-logo.svg" width="180" alt="Open25 logo">
</p>

# Open25-DM32

**Experimental firmware for the Baofeng DM-32UV, with two editions: Classic and Next.**

## This fork: fire paging and a desktop programmer

This is a fork of [Open25-DM32](https://github.com/tylerwatt12/Open25-DM32). It adds
these to the Classic edition:

- **Fire page.** On FM channels the radio listens for two-tone and long-tone pages
  and sounds an alert. Tones are typed in Hz (250 to 3500), up to eight sets, under
  **Tools > Fire page**. Minimum Tone A (0.3–3.0 s), Tone B (0.5–5.0 s), and Long
  tone (2.0–10.0 s) durations can also be adjusted in the radio under
  **Tools > Fire page > Tone times**. It is receive only: the radio never sends
  paging tones.
- **Monitor or Selective call, per channel.** A Monitor channel plays all traffic
  and alerts on a page. A Selective call channel stays quiet until one of your
  tones is heard, then opens for carrier-squelched voice (bypassing PL/DCS and
  Selective Call) for about 45 seconds without open-squelch static between
  transmissions.
- **Paging while scanning.** Scan stays on a channel while one of your tones is
  coming in.
- **Scan behind the selected channel.** The screen and the talk button stay on the
  channel you selected. Traffic found on another channel plays, and the talk button
  still transmits on your selected channel.
- **Open25 CPS for Windows**, in [`cps/`](cps/README.md): a desktop programmer for
  channels, zones, contacts, CTCSS and DCS tones, P25 and NXDN settings and the
  fire-page tones. It brings over the Baofeng programming left in the radio and
  keeps codeplug files on the PC.

It was developed on one DM-32UV (048 firmware, RF section A). One part is still to
be confirmed on a radio: the page alert on a Monitor channel while that channel's
audio is playing. Everything in the caution below applies to this fork too.

### Install this firmware

Write the `.bin` with the stock Baofeng DM-32UV DMR CPS, version 1.45:
[Baofeng_DM-32UV_CPS_v1.45.zip](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip).
The firmware updater is under **Tools** in that program. Select the file below.
When the write finishes, program the radio with [Open25 CPS](cps/README.md) in
this repository, with the radio turned on normally.

**What you need**

- [`firmware/open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin`](firmware/open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin).
  SHA-256 `8eee3c5d45bead6cf86048a73e4e37f639d719d06e7dacbad71cdf5606c9669e`
  (997,124 bytes). Fire page and scan on the DM32-nxdn-p25 base (where DMR
  repeater wake/reply works), with the DMR voice codec from Baofeng stock
  L01.048. See [firmware/README.md](firmware/README.md) and
  [vendor/dm32-nxdn-p25/FIRE_PAGE_PORT.md](vendor/dm32-nxdn-p25/FIRE_PAGE_PORT.md).
- [Baofeng DM-32UV CPS v1.45](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip).
- The radio's USB programming cable in the K1 jack (the USB-C socket only charges).

**Steps**

1. Install and open Baofeng DM-32UV CPS v1.45. Choose **Tools**, then the
   firmware updater, and select `open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin`.
2. Turn the radio **off**. Hold **PTT** and the **side key below PTT** (SK1), then
   turn the radio **on** while holding both. A steady green light means update
   mode. Connect the programming cable.
3. Start the upgrade and wait until it finishes.
4. Unplug the cable. Turn the radio off, then on again.
5. Open [Open25 CPS](cps/README.md) with the radio on normally and press
   **Read radio**.

**Flasher v3 does not install this file.** Skip
[Flasher v3](https://kd8zmm.com/open25-dm32/v3/firmware.html), the application ZIP
on the release, and the browser Classic CPS and Next CPS. A radio written that
way does not answer Open25 CPS. Those browser tools then report that MFKV is not
migrating and that the radio is native. Write the `.bin` again with the
firmware updater under **Tools** in
[CPS v1.45](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip),
power-cycle, and use Open25 CPS.

To go back to stock, repeat these steps with Baofeng's published stock `.bin`.

To rebuild from source instead, see [BUILD.md](BUILD.md#building-this-fork), then
add the codec from the stock firmware and wrap for the updater:

```sh
cd build/upstream
python3 tools/hrc7000_codec.py --stock /path/to/your/stock-firmware.bin \
    --image build/classic-test/rfoundry_dm32.bin -o build/classic-test/rfoundry_dm32_codec.bin
python3 tools/serial_loader.py --model dm32 build/classic-test/rfoundry_dm32_codec.bin \
    --wrap build/classic-test/open25-two-tone-BFUV32.bin
```

This fork has been loaded on a radio with the stock CPS firmware upgrade above.

The rest of this page is the Open25-DM32 project's own description. The tool
links and the **Get started** steps further down install upstream Classic r14.
They do not install the `.bin` in this repository.

> [!CAUTION]
>
> ### ⚠️ IMPORTANT — FCC Warning & Disclaimer
>
> **Open25-DM32 is experimental firmware. It is NOT approved for commercial, public safety, emergency, or other critical communications.**
>
> **FCC Certification:** The Baofeng DM-32UV is FCC Part 90 certified for certain DMR and analog FM transmissions. **It is NOT certified for P25.** Installing this firmware does not change that certification or make the radio legal to use for P25 on commercial or public safety radio systems.
>
> **Transmit Restrictions:** To help prevent illegal use, this firmware blocks P25 transmission on certain frequencies commonly used by police, fire, EMS, and other public safety agencies. The radio may still receive signals on these frequencies, but transmitting P25 is blocked.
>
> **These restrictions do not cover every public safety frequency.** Just because the firmware allows you to transmit on a frequency does not mean you are legally allowed to use it. See the frequency table for a full list of allowed P25 transmit ranges.
>
> **Your Responsibility:** You are responsible for following FCC rules and making sure you have permission to transmit. Do not use this firmware to access, interfere with, or transmit on public safety radio systems. Keep in mind that P25 trunked radios may transmit registration and affiliation messages even when you are not pressing PTT.
>
> **Disclaimer:** This firmware is provided **AS IS**, with no warranty. The developers are not responsible for illegal transmissions, interference, FCC fines, damaged radios, lost data, or any other problems caused by using this firmware, to the extent allowed by law.
>
> **DO NOT RELY ON THIS FIRMWARE FOR EMERGENCY COMMUNICATIONS.**

[![Donate via GitHub Sponsors](https://img.shields.io/badge/Donate-GitHub%20Sponsors-EA4AAA?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/tylerwatt12?metadata_project=open25-dm32)
[![Donate via Ko-fi](https://img.shields.io/badge/Donate-Ko--fi-FF6433?style=for-the-badge&logo=kofi&logoColor=white)](https://ko-fi.com/kd8zmm)

Open25-DM32 brings P25 to the DM-32, with programming from the radio's front
panel and browser tools for installation, programming, backup and recovery.
Both current builds include analog FM, DMR, conventional P25 and NXDN 4800/9600.
Classic keeps the RadioFoundry interface. Next adds a different interface and
P25 Phase 1 trunking.

**[Open the tools](https://kd8zmm.com/open25-dm32/)** ·
**[Classic CPS](https://kd8zmm.com/open25-dm32/classic-cps/)** ·
**[Next CPS](https://kd8zmm.com/open25-dm32/cps/)** ·
**[Flasher v3](https://kd8zmm.com/open25-dm32/v3/firmware.html)**

Report firmware and P25 problems to **[Open25-DM32 issues](https://github.com/tylerwatt12/Open25-DM32/issues)**.

## Choose your edition

| Open25-DM32 Classic | Open25-DM32 Next |
| :---: | :---: |
| ![Classic r14 Home screen in the light theme](images/classic-home.png) | ![Next Home screen in the light theme with the new glyphs and no product banner](images/next-home.png) |
| RadioFoundry interface with an Open25 / CLASSIC Home band | New interface with clock and a banner-free Home screen |
| ![Classic r14 P25 channel editor with NAC and TX contact](images/classic-settings.png) | ![Next P25 system editor in the light theme with the new glyphs, WACN and System ID](images/next-settings.png) |
| Conventional P25: NAC, contact target and radio ID | Trunked P25: systems, sites, WACN and System ID |
| **[0.1.0-rc1-r14 release candidate available](https://github.com/tylerwatt12/Open25-DM32/releases/tag/classic-0.1.0-rc1-r14)** | **Private development build · not publicly released** |

These screen examples use synthetic programming and the current native
renderers. Next is shown in light mode with its new glyphs. Both editions have
the Open25 signal-ring boot emblem. Classic keeps
its Home identity band; Next's Home banner has been removed. Both have light
and dark themes.

| Feature | Classic r14 | Next development build |
| --- | --- | --- |
| Analog FM | ✅ | ✅ |
| Conventional DMR | ✅ | ✅ |
| Conventional P25 Phase 1 | ✅ | ✅ |
| NXDN 4800 / 9600 | ✅ | ✅ |
| Trunked P25 Phase 1 | ❌ | ✅ |
| P25 encryption | ❌ | ✅ AES-256, DES-OFB, ADP/RC4 |
| Programming | Front panel · matched Classic CPS | Front panel · matching Next CPS development tools |
| Extended RX included by default | ✅ | ✅ |
| Source in this repository | ✅ | ❌ Private |


### Unreleased source update

Current `main` includes a P25 transmit guard adapted from
[RadioFoundry PR #745](https://github.com/RadioFoundry/RadioFoundry/pull/745).
Either WACN `BEE00`–`BEEFF` or System ID `00A` blocks P25 transmission when
that system identity is known. Trunking-enabled builds also refuse registration
and affiliation and wait for verified serving-system identity before access.
Reception remains available, and the guard has no override.

Ordinary conventional P25 uses NAC, unit and talkgroup IDs. The conventional
receive path applies this guard only if validated system-status link control
reveals a blocked trunked identity; it never treats a NAC as a System ID.
Observed carrier blocks last until reboot. This source does not add trunking
to the default Classic feature set.

This is source-only development version `open25-classic-0.1.0-rc1-r15-dev`.
Host regressions and firmware build/stack/reproducibility checks pass; new RF
qualification is pending. The downloadable release remains r14. To reproduce
released r14, use the `classic-0.1.0-rc1-r14` tag.

## Get started

For **this repository**, follow [Install this firmware](#install-this-firmware)
above. The file to write is
[`firmware/open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin`](firmware/open25-nxdn-p25-qcii-2026-12-04-BFUV32.bin),
using the firmware updater under **Tools** in
[Baofeng DM-32UV CPS v1.45](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip).
Then program
the radio with [Open25 CPS](cps/README.md).

Flasher v3 and the browser Classic and Next CPS are how the upstream project
installs Classic r14 from kd8zmm.com. They do not write this `.bin`, and Open25
CPS cannot read a radio that was written with them.

### Upstream project only

The upstream [Open25-DM32](https://github.com/tylerwatt12/Open25-DM32) Classic r14
release is a different firmware. Its own install uses
[Flasher v3](https://kd8zmm.com/open25-dm32/v3/firmware.html) and
[Classic CPS](https://kd8zmm.com/open25-dm32/classic-cps/). Leave that path for
someone installing upstream r14. It is not the install for the file in
`firmware/`.

## Programming

Program this fork from the radio's buttons or with [Open25 CPS](cps/README.md).
The stock Baofeng CPS cannot read this firmware after the upgrade. The upstream
browser [Classic CPS](https://kd8zmm.com/open25-dm32/classic-cps/) and
[Next CPS](https://kd8zmm.com/open25-dm32/cps/) program the upstream builds, and
their settings files are not interchangeable with Open25 CPS.

Classic r14 supports P25 group, private and all-call contacts, with separate
receive and transmit NACs. The CPS also supports FM, DMR and NXDN.

## Frequency table

Applies to both builds. All ranges are in MHz.

| Frequency range (MHz) | TX | RX |
| --- | --- | --- |
| 16–65 | ❌ | FM, DMR, P25, NXDN |
| 136–144 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 144–148 (US 2M HAM) | FM, DMR, P25, NXDN | FM, DMR, P25, NXDN |
| 148–151.820 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 151.820–151.940 (MURS) | FM, DMR, P25, NXDN | FM, DMR, P25, NXDN |
| 151.940–154.570 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 154.570–154.600 (MURS) | FM, DMR, P25, NXDN | FM, DMR, P25, NXDN |
| 154.600–174 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 174–400 | ❌ | FM, DMR, P25, NXDN |
| 400–420 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 420–450 (US 70CM HAM) | FM, DMR, P25, NXDN | FM, DMR, P25, NXDN |
| 450–462.550 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 462.550–462.725 (FRS/GMRS) | FM, DMR, P25, NXDN | FM, DMR, P25, NXDN |
| 462.725–467.550 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 467.550–467.725 (FRS/GMRS) | FM, DMR, P25, NXDN | FM, DMR, P25, NXDN |
| 467.725–480 | FM, DMR, NXDN | FM, DMR, P25, NXDN |
| 480–700 | ❌ | FM, DMR, P25, NXDN |
| 700–740 (Experimental with significantly reduced sensitivity) | ❌ | FM, DMR, P25, NXDN |
| 764–776 (Experimental with significantly reduced sensitivity) | ❌ | FM, DMR, P25, NXDN |
| 794–824 (Experimental with significantly reduced sensitivity) | ❌ | FM, DMR, P25, NXDN |
| 851–870 (Experimental with significantly reduced sensitivity) | ❌ | FM, DMR, P25, NXDN |

## Known limits

- P25 Phase 2 and LSM are not supported.
- Extended 700/800 MHz reception has not been fully tested on the hardware.
- Classic P25 transmit audio can be quieter than Next.
- Startup and programming-cable problems, NXDN recovery after damaged signals, and behavior during long periods of traffic are still being checked.
- CTCSS tones may drop while sending DTMF keypad tones.

Testing is ongoing. Support for a feature does not guarantee it will work with
every radio or system.

## Source and credits

Classic builds on [RadioFoundry](https://github.com/RadioFoundry/RadioFoundry).
See [LICENSE](LICENSE), [LICENSES](LICENSES), [notices](notices) and
[FORKING.md](FORKING.md) for licenses and credits, including the ISC mbelib notice.

This repository contains **Classic source only**. Next source is private.
Firmware downloads are hosted on kd8zmm.com.
**[BUILD.md](BUILD.md)** has the source and build instructions.

## Support the project

Donations help pay for development and testing:
[GitHub Sponsors](https://github.com/sponsors/tylerwatt12?metadata_project=open25-dm32) ·
[Ko-fi](https://ko-fi.com/kd8zmm).

Report bugs through [GitHub Issues](https://github.com/tylerwatt12/Open25-DM32/issues).
Include your edition, version, radio model and steps to repeat the problem.
Keep backups, keys and private radio data out of public reports.
