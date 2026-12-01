<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 Open25-DM32 Contributors -->

# Open25 CPS

A desktop programmer for a DM-32UV running the firmware in this repository. The
stock Baofeng CPS speaks a different protocol and cannot read this firmware.
Use the stock DMR CPS only to write
[`firmware/open25-classic-two-tone-2026-11-30-BFUV32.bin`](../firmware/open25-classic-two-tone-2026-11-30-BFUV32.bin).
That program is
[Baofeng DM-32UV CPS v1.45](https://baofeng.s3.amazonaws.com/Baofeng_DM-32UV_CPS_v1.45.zip),
and the firmware updater is under **Tools**. Flasher v3 does not install that
file. If Read radio fails and a browser CPS says MFKV is not migrating, or that
the radio is native, write the `.bin` again with that firmware updater,
power-cycle, and read from here with the radio on normally.

## What it needs

- Windows, with Python 3 installed from [python.org](https://www.python.org/downloads/)
  (developed with Python 3.13). It uses only what comes with Python.
- The DM-32UV programming cable in the K1 jack. The cable is a USB serial port;
  the radio's USB-C socket only charges.
- The radio turned on normally. The green firmware-update mode does not answer.

## Starting it

Double-click `Open25 CPS.bat`, or run `python dm32_cps.py` in this folder.

1. Pick the cable's COM port and press **Read radio**.
2. Edit on the tabs: **Radio**, **Channels**, **Zones**, **Contacts**, **Fire page**.
3. Press **Write radio**. Only what you changed is sent.

**Save** and **Open** keep a codeplug in a `.o25cp` file on the PC.

## What it edits

| Tab | Settings |
|---|---|
| Radio | Radio name, DMR ID, the two start-up text lines, group and private hang time |
| Channels | Name, frequencies, mode (FM, DMR, P25, NXDN), power, bandwidth, time-out, CTCSS and DCS tones, color code, time slot, contact, RX group, NAC or RAN, receive only, scan skip, and **Page**: Monitor or Selective call |
| Zones | Zone names and the channels in each zone |
| Contacts | DMR and P25 contacts |
| Fire page | Monitor on or off, and up to eight tone sets in Hz: two-tone, or one long tone |

Squelch, backlight, key beeps and the radio-wide transmit time-out are set on the
radio under **Settings**.

## A radio that still has its Baofeng programming

Installing this firmware leaves the Baofeng codeplug in the radio's memory, where
this firmware does not use it. On **Read radio**, when that codeplug has more
channels than the radio's current programming, the CPS brings its channels, zones
and contacts into the editor. **Write radio** then stores them for this firmware.
The first 84 channels are brought over.

## Checking the program

`python dm32_cps.py --self-test` runs the built-in checks without a radio and
prints `ok`.
