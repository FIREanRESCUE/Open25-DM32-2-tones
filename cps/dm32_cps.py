#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Open25-DM32 Contributors
"""Open25 CPS for the DM-32UV.

The stock Baofeng CPS speaks the vendor PROGRAM protocol. This firmware speaks the
open-firmware codeplug protocol (R / X / C) plus Q for the fire-page tones, on the
programming cable at 115200 8N1. Turn the radio on normally. The green firmware-update
light is a different mode and will not answer.

  python dm32_cps.py
  python dm32_cps.py --self-test
"""
import ctypes
import json
import os
import queue
import sys
import threading
import time
import zlib
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

OFFSET = 0x700000          # DM-32UV data-flash base of the open-firmware image
SECTOR = 4096
CHUNK = 512
WRITE_MAX = 1024       # a write request is an 8 byte header plus the bytes; the radio holds 2048
CH_SIZE = 56
CH_PER_BANK = 128
BANKS = 8
ZONE_SIZE = 0xB0
ZONES = 68
CONTACT_SIZE = 24
CONTACTS = 1024
PAGE_SLOTS = 8
BOOT_ADDR = 0x7540
BOOT_SIZE = 32
KV_ADDR = 0xE000          # one sector: channel tags for P25 and NXDN, plus the radio's other keyed settings
KV_SIZE = 4096
KV_MAGIC = 0x564B4652
KIND_P25 = 2
KIND_NXDN = 4
TAG_TX = 0x01
TAG_BASE_OWN = 0x02
TAG_FALLBACK = 0x04
P25_NAC_DEFAULT = 0x293
P25_NAC_ANY = 0xF7E
BAUD = 115200

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE = 2 ** 32 - 1 if sys.maxsize > 2 ** 32 else -1


class CpsError(Exception):
    pass


def bank_bitmap_addr(bank):
    if bank == 0:
        return 0x3780
    return 0x20000 + 0x7B1B0 + (bank - 1) * (16 + CH_PER_BANK * CH_SIZE)


def channel_addr(number):
    i = number - 1
    bank = i // CH_PER_BANK
    base = bank_bitmap_addr(bank) + 16
    return base + (i % CH_PER_BANK) * CH_SIZE


def contact_addr(number):
    return 0x20000 + 0x87620 + (number - 1) * CONTACT_SIZE


def name_of(raw, n=16):
    raw = bytes(raw[:n])
    if not raw or raw[0] in (0, 0xFF):
        return ""
    end = n
    for i, c in enumerate(raw):
        if c in (0, 0xFF):
            end = i
            break
    return raw[:end].decode("latin1", "replace")


def put_name(buf, text, n=16):
    encoded = text.encode("latin1", "replace")[:n]
    buf[:n] = b"\xff" * n
    buf[:len(encoded)] = encoded


def decode_freq(raw):
    word = int.from_bytes(raw[:4], "little")
    digits = f"{word:08X}"
    if any(c > "9" for c in digits):
        return 0
    return int(digits) * 10


def encode_freq(hz):
    units = int(round(hz / 10.0))
    if units < 0 or units > 99999999:
        raise CpsError("Frequency is out of range")
    return int(f"{units:08d}", 16).to_bytes(4, "little")


def mhz_text(hz):
    if not hz:
        return ""
    return f"{hz / 1_000_000:.5f}".rstrip("0").rstrip(".")


def parse_mhz(text):
    text = text.strip()
    if not text:
        raise CpsError("Enter a frequency in MHz")
    try:
        mhz = float(text)
    except ValueError:
        raise CpsError(f"Not a frequency: {text}")
    hz = int(round(mhz * 1_000_000 / 10.0)) * 10
    if hz < 100_000_000 or hz > 999_000_000:
        raise CpsError("Frequency must be between 100 and 999 MHz")
    return hz


def decode_id(raw):
    digits = "".join(f"{b:02X}" for b in raw[:4])
    if any(c > "9" for c in digits):
        return 0
    return int(digits)


def encode_id(number):
    number = int(number)
    if number < 0 or number > 99999999:
        raise CpsError("DMR ID must be 0 to 99999999")
    text = f"{number:08d}"
    return bytes(int(text[i:i + 2], 16) for i in (0, 2, 4, 6))


def tone_text(raw):
    """A PL field: CTCSS as Hz, DCS as D754, inverted DCS as D754I, or blank."""
    word = int.from_bytes(bytes(raw[:2]), "little")
    if word in (0, 0xFFFF):
        return ""
    if word & 0x8000:
        code = 0
        for shift in (8, 4, 0):
            digit = (word >> shift) & 0xF
            if digit > 7:
                return ""
            code = code * 8 + digit
        return f"D{code:03o}" + ("I" if word & 0x4000 else "")
    if word & 0x4000:
        return ""
    digits = f"{word:04X}"
    if any(c > "9" for c in digits):
        return ""
    tenths = int(digits)
    if not 300 <= tenths <= 3000:
        return ""
    return f"{tenths / 10:.1f}"


def encode_tone(text):
    text = text.strip().upper().replace(" ", "").replace("HZ", "")
    if text in ("", "NONE", "OFF", "CSQ"):
        return b"\xff\xff"
    if text.startswith("DCS"):
        text = "D" + text[3:]
    if text.startswith("D"):
        body = text[1:]
        inverted = body.endswith("I") or body.endswith("R")
        if inverted or body.endswith("N"):
            body = body[:-1]
        if len(body) != 3 or any(c not in "01234567" for c in body):
            raise CpsError("A DCS tone looks like D023, or D023I when the code is inverted")
        value = int(body, 8)
        word = ((value >> 6) & 7) << 8 | ((value >> 3) & 7) << 4 | (value & 7)
        word |= 0x8000 | (0x4000 if inverted else 0)
        return word.to_bytes(2, "little")
    try:
        hz = float(text)
    except ValueError:
        raise CpsError("A PL tone is a CTCSS frequency like 67.0, or a DCS code like D023")
    tenths = int(round(hz * 10))
    if tenths < 300 or tenths > 3000:
        raise CpsError("CTCSS must be 30.0 to 300.0 Hz")
    return int(f"{tenths:04d}", 16).to_bytes(2, "little")


def hang_text(byte):
    if byte == 0xFF:
        return ""
    text = f"{byte / 2:.1f}"
    return text.rstrip("0").rstrip(".")


def parse_hang(text, label):
    text = text.strip()
    if not text:
        return 0xFF
    try:
        seconds = float(text)
    except ValueError:
        raise CpsError(f"{label} is seconds, or blank for the radio's default")
    units = int(round(seconds * 2))
    if units < 0 or units > 254:
        raise CpsError(f"{label} must be 0 to 127 seconds")
    return units


def blank_channel():
    raw = bytearray(b"\xff" * CH_SIZE)
    for off in (0x18, 0x19, 0x1B, 0x25, 0x26, 0x2A, 0x2B, 0x2C, 0x2D, 0x30, 0x31, 0x32, 0x33, 0x37):
        raw[off] = 0
    raw[0x20:0x24] = b"\xff\xff\xff\xff"
    raw[0x2E:0x30] = b"\x00\x00"
    return raw


def blank_contact():
    return bytearray(b"\xff" * CONTACT_SIZE)


def blank_zone():
    raw = bytearray(b"\xff" * 16 + b"\x00" * (ZONE_SIZE - 16))
    return raw


# The Baofeng codeplug stays in data flash at 0x1000, one 4 KB page per logical block.
# Open25's own codeplug is a different image and starts empty except for six simplex channels.
STOCK_BASE = 0x1000
STOCK_PAGES = 200
STOCK_PAGE = 0x1000


def stock_power(bits):
    return {0: 3, 1: 6, 2: 9}.get(bits, 0)


def stock_channel(rec, contact):
    rx = decode_freq(rec[0x10:0x14])
    tx = decode_freq(rec[0x14:0x18])
    if not rx or not tx or rec[0] in (0, 0xFF):
        return None
    raw = blank_channel()
    put_name(raw, name_of(rec))
    raw[0x10:0x14] = rec[0x10:0x14]
    raw[0x14:0x18] = rec[0x14:0x18]
    raw[0x18] = 1 if rec[0x18] & 0x10 else 0
    raw[0x19] = stock_power((rec[0x18] >> 1) & 0x3)
    raw[0x20:0x24] = rec[0x21:0x25]
    raw[0x2B] = 0
    raw[0x2C] = rec[0x1D] & 0x0F
    raw[0x2E:0x30] = int(contact).to_bytes(2, "little")
    if rec[0x1D] & 0x10:
        raw[0x31] |= 0x40
    if rec[0x19] & 0x80:
        raw[0x33] |= 0x02
    return raw


def stock_contact(rec):
    if rec[0x02] in (0, 0xFF):
        return None
    raw = blank_contact()
    put_name(raw, name_of(rec[0x02:0x12]))
    raw[16:20] = encode_id(int.from_bytes(rec[0x13:0x16], "little"))
    raw[0x14] = 1 if rec[0x16] == 3 else 0
    return raw


def convert_stock(blocks, general):
    """Turn Baofeng logical blocks into the open-firmware records this CPS edits."""
    channels_block = blocks.get(0x12)
    if not channels_block or len(channels_block) < 0x10:
        return None
    count = int.from_bytes(channels_block[0:2], "little")
    if count < 1 or count > 84:
        return None
    tx = blocks.get(0x42, b"")
    channels = {}
    for n in range(1, count + 1):
        start = 0x10 + 48 * (n - 1)
        rec = channels_block[start:start + 48]
        if len(rec) < 48:
            break
        contact = tx[2 * (n - 1) + 1] if len(tx) >= 2 * n else 0
        if contact == 0xFF:
            contact = 0
        raw = stock_channel(rec, contact)
        if raw is not None:
            channels[n] = raw
    if not channels:
        return None
    contacts = {}
    book = blocks.get(0x44, b"")
    for n in range(1, len(book) // 24 + 1):
        raw = stock_contact(book[(n - 1) * 24:n * 24])
        if raw is not None:
            contacts[n] = raw
    zones = {}
    zone_bitmap = bytearray(32)
    zone_block = blocks.get(0x5C, b"")
    zone_count = zone_block[0] if zone_block else 0
    if zone_count > ZONES:
        zone_count = ZONES
    for i in range(zone_count):
        start = 0x10 + 145 * i
        rec = zone_block[start:start + 145]
        if len(rec) < 0x11 or rec[0] in (0, 0xFF):
            continue
        nch = rec[0x10]
        if nch > 64:
            nch = 64
        numbers = []
        for k in range(nch):
            off = 0x11 + 2 * k
            if off + 2 > len(rec):
                break
            number = int.from_bytes(rec[off:off + 2], "little")
            if number:
                numbers.append(number)
        zone = blank_zone()
        put_name(zone, name_of(rec))
        put_zone_channels(zone, numbers)
        zones[i] = zone
        bit_set(zone_bitmap, i, True)
    bitmaps = [bytearray(16) for _ in range(BANKS)]
    for number in channels:
        bit_set(bitmaps[(number - 1) // CH_PER_BANK], (number - 1) % CH_PER_BANK, True)
    ident = blocks.get(0x67, b"")
    if len(ident) >= 0x13 and ident[0]:
        general = bytearray(general)
        general[8:12] = encode_id(int.from_bytes(ident[0x10:0x13], "little"))
        put_name(general, name_of(ident[0x13:0x20]), 8)
    return {
        "general": general,
        "bitmaps": bitmaps,
        "channels": channels,
        "zone_bitmap": zone_bitmap,
        "zones": zones,
        "contacts": contacts,
    }


CODEPLUG_FORMAT = "open25-dm32-codeplug"


def _hex_bytes(raw, size, label):
    try:
        data = bytes.fromhex(raw)
    except (TypeError, ValueError):
        raise CpsError(f"{label} is not valid data")
    if len(data) != size:
        raise CpsError(f"{label} is the wrong size")
    return bytearray(data)


def pack_codeplug(general, bitmaps, channels, zone_bitmap, zones, contacts, page, boot=None, kv=None):
    """The records the radio stores, as text, including fields the lists do not show."""
    used_channels = {}
    for number, raw in channels.items():
        if not 1 <= number <= BANKS * CH_PER_BANK:
            continue
        bank = (number - 1) // CH_PER_BANK
        if bit_get(bitmaps[bank], (number - 1) % CH_PER_BANK):
            used_channels[str(number)] = bytes(raw).hex()
    used_zones = {}
    for slot, raw in zones.items():
        if 0 <= slot < ZONES and bit_get(zone_bitmap, slot):
            used_zones[str(slot)] = bytes(raw).hex()
    used_contacts = {}
    for number, raw in contacts.items():
        if 1 <= number <= CONTACTS and raw[0] not in (0, 0xFF) and raw[0x14] != 0xFF:
            used_contacts[str(number)] = bytes(raw).hex()
    page_out = None
    if page is not None:
        page_out = {
            "on": bool(page["on"]),
            "audio": 1 if page.get("audio") else 0,
            "slots": [{"kind": int(s["kind"]), "a": int(s["a"]), "b": int(s["b"])} for s in page["slots"]],
        }
    return {
        "format": CODEPLUG_FORMAT,
        "version": 1,
        "general": bytes(general).hex(),
        "bitmaps": [bytes(b).hex() for b in bitmaps],
        "channels": used_channels,
        "zone_bitmap": bytes(zone_bitmap).hex(),
        "zones": used_zones,
        "contacts": used_contacts,
        "page": page_out,
        "boot": bytes(boot).hex() if boot is not None else None,
        "kv": bytes(kv).hex() if kv is not None else None,
    }


def unpack_codeplug(doc):
    if not isinstance(doc, dict) or doc.get("format") != CODEPLUG_FORMAT or doc.get("version") != 1:
        raise CpsError("This file is not an Open25 DM-32 codeplug.")
    general = _hex_bytes(doc["general"], 40, "Radio settings")
    maps = doc["bitmaps"]
    if not isinstance(maps, list) or len(maps) != BANKS:
        raise CpsError("The channel map is missing")
    bitmaps = [_hex_bytes(item, 16, f"Channel bank {i + 1}") for i, item in enumerate(maps)]
    channels = {}
    if not isinstance(doc["channels"], dict):
        raise CpsError("The channel list is missing")
    for key, value in doc["channels"].items():
        number = int(key)
        if not 1 <= number <= BANKS * CH_PER_BANK:
            raise CpsError(f"Channel {key} is out of range")
        channels[number] = _hex_bytes(value, CH_SIZE, f"Channel {number}")
    zone_bitmap = _hex_bytes(doc["zone_bitmap"], 32, "Zone map")
    zones = {}
    if not isinstance(doc["zones"], dict):
        raise CpsError("The zone list is missing")
    for key, value in doc["zones"].items():
        slot = int(key)
        if not 0 <= slot < ZONES:
            raise CpsError(f"Zone {key} is out of range")
        zones[slot] = _hex_bytes(value, ZONE_SIZE, f"Zone {slot + 1}")
    contacts = {}
    if not isinstance(doc["contacts"], dict):
        raise CpsError("The contact list is missing")
    for key, value in doc["contacts"].items():
        number = int(key)
        if not 1 <= number <= CONTACTS:
            raise CpsError(f"Contact {key} is out of range")
        contacts[number] = _hex_bytes(value, CONTACT_SIZE, f"Contact {number}")
    page = doc.get("page")
    if page is not None:
        slots_in = page.get("slots") if isinstance(page, dict) else None
        if not isinstance(slots_in, list) or len(slots_in) != PAGE_SLOTS:
            raise CpsError("The fire page in this file is incomplete")
        slots = []
        for i, slot in enumerate(slots_in):
            kind = int(slot["kind"])
            if kind not in (0, 1, 2):
                raise CpsError(f"Fire page slot {i + 1} has an unknown type")
            slots.append({"kind": kind, "a": int(slot["a"]), "b": int(slot["b"])})
        page = {"on": bool(page.get("on")), "audio": 1 if page.get("audio") else 0, "slots": slots}
    boot = bytearray(b"\xff" * BOOT_SIZE)
    if doc.get("boot"):
        boot = _hex_bytes(doc["boot"], BOOT_SIZE, "Intro text")
    kv = None
    if doc.get("kv"):
        kv = _hex_bytes(doc["kv"], KV_SIZE, "P25 and NXDN settings")
    return general, bitmaps, channels, zone_bitmap, zones, contacts, page, boot, kv


STARTER_RX = {145500000, 146520000, 146550000, 433500000, 446000000, 446500000}


def is_starter(channels, contacts):
    """Open25's built-in simplex set: what a radio shows before its own codeplug is written."""
    if contacts or len(channels) != 6:
        return False
    return {decode_freq(raw[0x10:0x14]) for raw in channels.values()} == STARTER_RX


def name_check(raw):
    """The tag's check of a channel name: FNV-1a over 16 bytes, 0xFF padding counted as the end."""
    h = 2166136261
    end = False
    for i in range(16):
        c = 0 if end else raw[i]
        if c == 0xFF:
            c = 0
        end = end or c == 0
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return (h ^ (h >> 16)) & 0xFFFF


def kv_info(sector):
    """'valid', 'empty', 'newer' or 'bad', plus the header length and the entry bytes."""
    sector = bytes(sector)
    if len(sector) != KV_SIZE:
        return "bad", 16, b""
    magic = int.from_bytes(sector[:4], "little")
    if magic != KV_MAGIC:
        return ("empty", 16, b"") if sector[:16] == b"\xff" * 16 else ("bad", 16, b"")
    if sector[4] > 1:
        return "newer", 16, b""
    if sector[4] != 1:
        return "bad", 16, b""
    hdr = sector[5]
    length = int.from_bytes(sector[6:8], "little")
    crc = int.from_bytes(sector[8:12], "little")
    if hdr < 16 or hdr + length > KV_SIZE:
        return "bad", 16, b""
    data = sector[hdr:hdr + length]
    if (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        return "bad", hdr, b""
    return "valid", hdr, data


def kv_walk(data):
    entries = []
    seen = set()
    at = 0
    while at < len(data):
        if at + 4 > len(data):
            return None
        key = int.from_bytes(data[at:at + 2], "little")
        n = int.from_bytes(data[at + 2:at + 4], "little")
        if at + 4 + n > len(data):
            return None
        if key not in seen:
            entries.append((key, bytearray(data[at + 4:at + 4 + n])))
            seen.add(key)
        at += 4 + n
    return entries


def kv_finish(hdr, data, head):
    sector = bytearray(b"\xff" * KV_SIZE)
    sector[:hdr] = head[:hdr]
    sector[hdr:hdr + len(data)] = data
    sector[0:4] = KV_MAGIC.to_bytes(4, "little")
    sector[4] = 1
    sector[5] = hdr
    sector[6:8] = len(data).to_bytes(2, "little")
    sector[8:12] = (zlib.crc32(data) & 0xFFFFFFFF).to_bytes(4, "little")
    return sector


def kv_apply(sector, key, value):
    """Put value at key, or drop the key when value is None. Other keys stay."""
    state, hdr, data = kv_info(sector)
    if state == "newer":
        raise CpsError("P25 and NXDN settings were written by newer firmware, so they were left unchanged.")
    if state == "bad":
        raise CpsError("The P25 and NXDN settings could not be read.")
    if state == "empty":
        hdr, data, head = 16, b"", bytearray(16)
    else:
        head = bytearray(sector[:hdr])
    entries = kv_walk(data)
    if entries is None:
        raise CpsError("The P25 and NXDN settings could not be read.")
    out = bytearray()
    found = False
    for k, val in entries:
        if k == key:
            found = True
            if value is None:
                continue
            val = bytearray(value)
        out += int(k).to_bytes(2, "little") + len(val).to_bytes(2, "little") + val
    if value is not None and not found:
        val = bytes(value)
        if len(out) + 4 + len(val) > KV_SIZE - hdr:
            raise CpsError("There is no room left for another P25 or NXDN channel.")
        out += int(key).to_bytes(2, "little") + len(val).to_bytes(2, "little") + val
    return kv_finish(hdr, out, head)


def tag_key(number):
    return 0x0400 + number - 1


def tag_parse(value):
    if len(value) < 5 or value[0] in (0, 0xFF):
        return None
    flags = value[4]
    if flags & TAG_FALLBACK and len(value) < 9:
        return None
    at = 9 if flags & TAG_FALLBACK else 5
    return {
        "kind": value[0], "system": value[1], "check": int.from_bytes(value[2:4], "little"),
        "flags": flags, "params": bytes(value[at:]), "raw": bytes(value),
    }


def tag_live(tag, raw):
    if tag is None or tag["check"] != name_check(raw[:16]):
        return False
    return bool(tag["flags"] & TAG_BASE_OWN) or (raw[0x18] == 1 and bool(raw[0x33] & 0x04))


def air_name(tag, raw):
    if not tag_live(tag, raw):
        return None
    return {KIND_P25: "P25", KIND_NXDN: "NXDN"}.get(tag["kind"])


def tags_in(sector):
    state, _hdr, data = kv_info(sector)
    if state != "valid":
        return {}
    entries = kv_walk(data) or []
    out = {}
    for key, val in entries:
        if 0x0400 <= key < 0x0400 + BANKS * CH_PER_BANK:
            out[key - 0x0400 + 1] = bytes(val)
    return out


def parse_nac(text, label):
    text = text.strip().upper()
    if text in ("", "293"):
        return P25_NAC_DEFAULT
    if text in ("F7E", "ANY"):
        return P25_NAC_ANY
    try:
        value = int(text, 16)
    except ValueError:
        raise CpsError(f"{label} is three hex digits, 293, or F7E to hear every NAC")
    if not 0 <= value <= 0xFFF or value == 0xF7F:
        raise CpsError(f"{label} must be 000 to FFF, or F7E")
    return value


def nac_text(value):
    return "F7E" if value == P25_NAC_ANY else f"{value:03X}"


def p25_decode(params):
    selective = bool(params) and (params[0] & 0x03) == 1

    def field(at, default):
        if at + 2 > len(params):
            return default
        word = int.from_bytes(params[at:at + 2], "little")
        if word & 0x8000 and (word & 0x7000) == 0:
            value = word & 0xFFF
            return default if value == 0xF7F else value
        return default

    rx = field(1, P25_NAC_DEFAULT)
    if rx == 0xF7F:
        rx = P25_NAC_DEFAULT
    tx_default = P25_NAC_DEFAULT if rx == P25_NAC_ANY else rx
    tx = field(3, tx_default)
    if tx in (P25_NAC_ANY, 0xF7F):
        tx = tx_default
    return rx, tx, selective


def p25_encode(rx, tx, selective):
    out = bytearray(5)
    out[0] = 1 if selective else 0
    tx_default = P25_NAC_DEFAULT if rx == P25_NAC_ANY else rx
    if rx != P25_NAC_DEFAULT:
        out[1:3] = (0x8000 | (rx & 0xFFF)).to_bytes(2, "little")
    if tx != tx_default:
        out[3:5] = (0x8000 | (tx & 0xFFF)).to_bytes(2, "little")
    return out


def nxdn_decode(params):
    flags = params[0] if params else 0
    rx = params[1] if len(params) > 1 else 0
    tx_byte = params[2] if len(params) > 2 else 0
    if rx > 63:
        rx = 0
    tx = tx_byte & 63 if (tx_byte & 0xC0) == 0x80 else (rx or 1)
    return not bool(flags & 0x04), rx, tx, (flags & 0x03) == 1


def nxdn_encode(rate9600, rx, tx, selective):
    rx = 0 if rx > 63 else rx
    out = bytearray(3)
    out[0] = (1 if selective else 0) | (0 if rate9600 else 0x04)
    out[1] = rx
    out[2] = 0 if tx == (rx or 1) else (0x80 | (tx & 63))
    return out


def build_tag(raw, kind, rx_only, params, old):
    flags = 0 if rx_only else TAG_TX
    system = 0xFF
    if old and old["kind"] == kind:
        flags = (old["flags"] & ~TAG_TX) | flags
        system = old["system"]
        if len(old["params"]) > len(params):
            params = bytes(params) + old["params"][len(params):]
        if old["flags"] & TAG_FALLBACK:
            value = bytearray(old["raw"][:9]) + bytearray(params)
            value[1] = system
            value[2:4] = name_check(raw[:16]).to_bytes(2, "little")
            value[4] = flags
            return value
    value = bytearray(5 + len(params))
    value[0] = kind
    value[1] = system
    value[2:4] = name_check(raw[:16]).to_bytes(2, "little")
    value[4] = flags & ~TAG_FALLBACK
    value[5:] = params
    return value


def commit_mode_tag(sector, number, raw, mode, rx_only, p25, nxdn):
    key = tag_key(number)
    if mode not in ("P25", "NXDN"):
        return kv_apply(sector, key, None)
    kind = KIND_P25 if mode == "P25" else KIND_NXDN
    params = p25_encode(*p25) if mode == "P25" else nxdn_encode(*nxdn)
    old = None
    state, _hdr, data = kv_info(sector)
    if state == "valid":
        for k, val in kv_walk(data) or []:
            if k == key:
                old = tag_parse(val)
                break
    return kv_apply(sector, key, build_tag(raw, kind, rx_only, params, old))


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ("ReadIntervalTimeout", ctypes.c_ulong),
        ("ReadTotalTimeoutMultiplier", ctypes.c_ulong),
        ("ReadTotalTimeoutConstant", ctypes.c_ulong),
        ("WriteTotalTimeoutMultiplier", ctypes.c_ulong),
        ("WriteTotalTimeoutConstant", ctypes.c_ulong),
    ]


class Port:
    """115200 8N1 COM port via Win32, so the CPS needs no extra packages."""

    def __init__(self, name):
        import ctypes
        self.ctypes = ctypes
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.CreateFileW.restype = ctypes.c_void_p
        self.k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
                                       ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
        self.k.BuildCommDCBW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        self.k.BuildCommDCBW.restype = ctypes.c_int
        self.k.SetCommState.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.k.SetCommState.restype = ctypes.c_int
        self.k.SetCommTimeouts.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.k.SetCommTimeouts.restype = ctypes.c_int
        self.k.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                     ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
        self.k.WriteFile.restype = ctypes.c_int
        self.k.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                    ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
        self.k.ReadFile.restype = ctypes.c_int
        self.k.CloseHandle.argtypes = [ctypes.c_void_p]
        self.k.PurgeComm.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        path = "\\\\.\\" + name
        self.h = self.k.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        if not self.h or self.h == ctypes.c_void_p(-1).value:
            err = ctypes.get_last_error()
            raise CpsError(f"Cannot open {name} (Windows error {err}). Close the Baofeng CPS if it has the port.")
        built = ctypes.create_string_buffer(64)
        if not self.k.BuildCommDCBW(f"baud={BAUD} parity=N data=8 stop=1", built):
            self.close()
            raise CpsError(f"Cannot set {BAUD} 8N1 on {name}")
        if not self.k.SetCommState(self.h, built):
            self.close()
            raise CpsError(f"Cannot set {BAUD} 8N1 on {name}")
        timeouts = COMMTIMEOUTS(20, 0, 20, 0, 1000)
        if not self.k.SetCommTimeouts(self.h, ctypes.byref(timeouts)):
            self.close()
            raise CpsError(f"Cannot set timeouts on {name}")
        self.k.PurgeComm(self.h, 0x000F)

    def write(self, data):
        n = self.ctypes.c_ulong(0)
        buf = self.ctypes.create_string_buffer(bytes(data))
        ok = self.k.WriteFile(self.h, buf, len(data), self.ctypes.byref(n), None)
        if not ok or n.value != len(data):
            raise CpsError("Write to the radio failed")

    def read(self, count, timeout):
        end = time.monotonic() + timeout
        out = bytearray()
        while len(out) < count and time.monotonic() < end:
            chunk = self.ctypes.create_string_buffer(count - len(out))
            n = self.ctypes.c_ulong(0)
            ok = self.k.ReadFile(self.h, chunk, count - len(out), self.ctypes.byref(n), None)
            if not ok:
                raise CpsError("Read from the radio failed")
            if n.value:
                out += chunk.raw[:n.value]
        return bytes(out)

    def close(self):
        if getattr(self, "h", None):
            self.k.CloseHandle(self.h)
            self.h = None


def com_ports():
    import winreg
    found = []
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
    except OSError:
        return found
    i = 0
    while True:
        try:
            _name, value, _kind = winreg.EnumValue(key, i)
        except OSError:
            break
        found.append(value)
        i += 1
    winreg.CloseKey(key)
    return sorted(found, key=lambda s: (len(s), s))


class Session:
    def __init__(self, port_name):
        self.port = Port(port_name)
        self.timeout = 2.0

    def close(self):
        self.port.close()

    def _expect(self, want, what, timeout=None):
        got = self.port.read(len(want), self.timeout if timeout is None else timeout)
        if got != want:
            raise CpsError(f"{what}: the radio replied {got!r}")
        return got

    def control(self, *args):
        self.port.write(bytes(args))
        got = self.port.read(1, self.timeout)
        if got != b"-":
            raise CpsError(f"Control {args!r}: the radio replied {got!r}")

    def read_at(self, addr, length):
        out = bytearray()
        while length:
            n = min(CHUNK, length)
            self.port.write(bytes([0x52, 1]) + addr.to_bytes(4, "big") + n.to_bytes(2, "big"))
            kind = self.port.read(1, self.timeout)
            if kind != b"R":
                raise CpsError(f"Read at {addr:#x} failed ({kind!r}). Is the radio on, and not in update mode?")
            ln = int.from_bytes(self.port.read(2, self.timeout), "big")
            data = self.port.read(ln, self.timeout + ln / 4000)
            if len(data) != ln or ln != n:
                raise CpsError(f"Short read at {addr:#x}: {len(data)} of {n}")
            out += data
            addr += n
            length -= n
        return bytes(out)

    def read_mem(self, addr, length):
        return self.read_at(addr + OFFSET, length)

    def read_stock(self, progress=None):
        """Logical blocks of the Baofeng codeplug, still in the radio below 7 MB."""
        where = {}
        for page in range(STOCK_PAGES):
            if progress and page % 40 == 0:
                progress(page)
            block_id = self.read_at(STOCK_BASE + page * STOCK_PAGE + 0xFFF, 1)[0]
            if block_id not in (0x00, 0xFF) and block_id not in where:
                where[block_id] = STOCK_BASE + page * STOCK_PAGE
        if 0x12 not in where:
            return None
        blocks = {}
        for block_id in (0x12, 0x42, 0x44, 0x5C, 0x67):
            if block_id in where:
                blocks[block_id] = self.read_at(where[block_id], 0xFFF)
        return blocks

    def open_programming(self, writing):
        self.control(0x43, 0)
        self.control(0x43, 6, 2)
        if writing:
            self.control(0x43, 6, 4)
        else:
            self.control(0x43, 6, 3)

    def close_programming(self):
        self.control(0x43, 5)

    def write_changes(self, spans, progress=None):
        """spans: list of (image address, bytes). Merged into the sectors the radio already holds."""
        by_sector = {}
        for addr, data in spans:
            data = bytes(data)
            pos = 0
            while pos < len(data):
                phys = addr + pos + OFFSET
                room = SECTOR - (phys % SECTOR)
                take = min(room, len(data) - pos)
                by_sector.setdefault(phys // SECTOR, []).append((phys, data[pos:pos + take]))
                pos += take
        items = sorted(by_sector.items())
        for i, (sector, pieces) in enumerate(items, 1):
            if 0x710000 <= sector * SECTOR < 0x711000:
                raise CpsError("Refusing to write the calibration area")
            prepare = bytes([0x58, 1]) + sector.to_bytes(3, "big")
            self.port.write(prepare)
            reply = self.port.read(2, self.timeout)
            if reply == b"-":
                self.port.write(prepare)
                reply = self.port.read(2, self.timeout)
            if reply != b"X\x01":
                raise CpsError(f"Could not prepare sector {sector:#x} ({reply!r})")
            for phys, chunk in pieces:
                off = 0
                while off < len(chunk):
                    part = chunk[off:off + WRITE_MAX]
                    self.port.write(bytes([0x58, 2]) + (phys + off).to_bytes(4, "big") +
                                    len(part).to_bytes(2, "big") + part)
                    self._expect(b"X\x02", f"write at {phys + off:#x}", 4)
                    off += len(part)
            self.port.write(b"X\x03")
            self._expect(b"X\x03", f"commit sector {sector:#x}", 8)
            if progress:
                progress(i, len(items))

    def read_page(self):
        self.port.write(b"QR")
        kind = self.port.read(1, 0.6)
        if kind != b"Q":
            while self.port.read(64, 0.05):
                pass
            return None
        rest = self.port.read(2 + PAGE_SLOTS * 6, 1.0)
        if len(rest) != 2 + PAGE_SLOTS * 6:
            raise CpsError("Short fire-page reply")
        slots = []
        for i in range(PAGE_SLOTS):
            raw = rest[2 + i * 6:2 + (i + 1) * 6]
            slots.append({
                "kind": raw[0] if raw[0] in (0, 1, 2) else 0,
                "a": int.from_bytes(raw[2:4], "little"),
                "b": int.from_bytes(raw[4:6], "little"),
            })
        return {"on": rest[0] != 0, "audio": 1 if rest[1] else 0, "slots": slots}

    def write_page(self, page):
        body = bytearray([ord("Q"), ord("W"), 1 if page["on"] else 0, 1 if page.get("audio") else 0])
        for slot in page["slots"]:
            kind = slot["kind"] if slot["kind"] in (0, 1, 2) else 0
            body.append(kind)
            body.append(0)
            body += int(slot["a"]).to_bytes(2, "little")
            body += int(slot["b"]).to_bytes(2, "little")
        self.port.write(bytes(body))
        self._expect(b"QW", "save fire page", 8)


def bit_get(bitmap, index):
    return (bitmap[index // 8] >> (index % 8)) & 1


def bit_set(bitmap, index, on):
    mask = 1 << (index % 8)
    if on:
        bitmap[index // 8] |= mask
    else:
        bitmap[index // 8] &= ~mask


def channel_view(number, raw):
    mode = raw[0x18]
    mode_name = {0: "FM", 1: "DMR"}.get(mode, f"Mode {mode}")
    slot = 2 if raw[0x31] & 0x40 else 1
    contact = int.from_bytes(raw[0x2E:0x30], "little")
    return {
        "number": number,
        "name": name_of(raw),
        "rx": mhz_text(decode_freq(raw[0x10:0x14])),
        "tx": mhz_text(decode_freq(raw[0x14:0x18])),
        "mode": mode_name,
        "cc": str(raw[0x2C] & 0x0F) if mode == 1 else "",
        "slot": str(slot) if mode == 1 else "",
        "contact": str(contact) if contact else "",
        "page": "Selective" if mode != 1 and raw[0x33] & 0x08 else "Monitor",
        "tone": tone_text(raw[0x20:0x22]),
    }


def apply_channel_form(raw, form):
    put_name(raw, form["name"].strip())
    raw[0x10:0x14] = encode_freq(parse_mhz(form["rx"]))
    raw[0x14:0x18] = encode_freq(parse_mhz(form["tx"]))
    air = form["mode"] in ("P25", "NXDN")
    if form["mode"] == "FM":
        raw[0x18] = 0
    else:
        raw[0x18] = 1          # P25 and NXDN keep a DMR record; the tag says which mode it really is
    raw[0x19] = form["power"]
    cc = int(form["cc"])
    if not 0 <= cc <= 15:
        raise CpsError("Color code is 0 to 15")
    raw[0x2C] = cc
    if form["slot"] == "2":
        raw[0x31] |= 0x40
    else:
        raw[0x31] &= ~0x40
    flag4 = raw[0x33] & ~0x6E
    if form["wide"]:
        flag4 |= 0x02
    if air or form["rxonly"]:
        flag4 |= 0x04
    if form.get("selective"):
        flag4 |= 0x08
    if form.get("scan_skip"):
        flag4 |= 0x20
    if form.get("vox"):
        flag4 |= 0x40
    raw[0x33] = flag4
    raw[0x20:0x22] = encode_tone(form.get("rx_tone", ""))
    raw[0x22:0x24] = encode_tone(form.get("tx_tone", ""))
    tot = int(form.get("tot") or "0")
    if tot < 0 or tot > 495 or tot % 15:
        raise CpsError("Time-out is 0 for the radio's, or 15 to 495 in steps of 15 seconds")
    raw[0x1B] = tot // 15
    listen = int(form.get("listen") or "0")
    if not 0 <= listen <= 255:
        raise CpsError("RX group is 0 for none, or 1 to 255")
    raw[0x2B] = listen
    ident = str(form.get("dmr_id") or "").strip()
    dmr_id = int(ident) if ident else 0
    if dmr_id < 0 or dmr_id > 16776415:
        raise CpsError("Channel DMR ID is blank for the radio's, or 1 to 16776415")
    flags = raw[0x26] & ~0xE4
    if dmr_id:
        flags |= 0x80
        raw[0x27] = (dmr_id >> 16) & 0xFF
        raw[0x28] = (dmr_id >> 8) & 0xFF
        raw[0x29] = dmr_id & 0xFF
    else:
        raw[0x27:0x2A] = b"\x00\x16\x00"
    if form.get("no_beep"):
        flags |= 0x40
    if form.get("no_eco"):
        flags |= 0x20
    if form.get("dmo"):
        flags |= 0x04
    raw[0x26] = flags
    burst = raw[0x2A]
    if burst == 0xFF:
        burst = 0xCF if form.get("burst") else 0
    burst = (burst & ~0x40) | (0x40 if form.get("burst") else 0)
    raw[0x2A] = burst
    alias = raw[0x30] & ~0x0F
    if form.get("gps1"):
        alias |= 0x01
    if form.get("alias1"):
        alias |= 0x02
    if form.get("gps2"):
        alias |= 0x04
    if form.get("alias2"):
        alias |= 0x08
    raw[0x30] = alias
    contact = int(form["contact"] or "0")
    if not 0 <= contact <= CONTACTS:
        raise CpsError("Contact number is 0 for none, or 1 to 1024")
    raw[0x2E:0x30] = contact.to_bytes(2, "little")


def zone_channels(raw):
    out = []
    for i in range(80):
        n = int.from_bytes(raw[16 + i * 2:18 + i * 2], "little")
        if n == 0:
            break
        out.append(n)
    return out


def put_zone_channels(raw, numbers):
    if len(numbers) > 80:
        raise CpsError("A zone holds at most 80 channels")
    raw[16:] = b"\x00" * (ZONE_SIZE - 16)
    for i, n in enumerate(numbers):
        raw[16 + i * 2:18 + i * 2] = int(n).to_bytes(2, "little")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Open25 DM-32 CPS")
        self.geometry("980x680")
        self.minsize(860, 560)
        self.jobs = queue.Queue()
        self.busy = False
        self.loaded = False
        self.page_supported = False
        self.general = bytearray(40)
        self.general_orig = bytes(40)
        self.boot = bytearray(b"\xff" * BOOT_SIZE)
        self.boot_orig = bytes(self.boot)
        self.kv = bytearray(b"\xff" * KV_SIZE)
        self.kv_orig = bytes(self.kv)
        self.kv_loaded = False
        self.tags = {}
        self.bitmaps = []
        self.bitmaps_orig = []
        self.channels = {}
        self.channels_orig = {}
        self.zone_bitmap = bytearray(32)
        self.zone_bitmap_orig = bytes(32)
        self.zones = {}
        self.zones_orig = {}
        self.contacts = {}
        self.contacts_orig = {}
        self.page = {"on": False, "slots": [{"kind": 0, "a": 0, "b": 0} for _ in range(PAGE_SLOTS)]}
        self.page_orig = None
        self.codeplug_path = None
        self._build()
        self.after(100, self._poll)
        self.refresh_ports()

    def _build(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Port").pack(side="left")
        self.port = ttk.Combobox(top, width=12, state="readonly")
        self.port.pack(side="left", padx=(4, 8))
        ttk.Button(top, text="Refresh", command=self.refresh_ports).pack(side="left")
        self.read_btn = ttk.Button(top, text="Read radio", command=self.read_radio)
        self.read_btn.pack(side="left", padx=(12, 4))
        self.write_btn = ttk.Button(top, text="Write radio", command=self.write_radio)
        self.write_btn.pack(side="left")
        self.open_btn = ttk.Button(top, text="Open", command=self.open_file)
        self.open_btn.pack(side="left", padx=(12, 4))
        self.save_btn = ttk.Button(top, text="Save", command=self.save_file)
        self.save_btn.pack(side="left")
        self.status = ttk.Label(top, text="Turn the radio on. Do not hold PTT. Pick the programming-cable port.")
        self.status.pack(side="left", padx=12)

        note = ttk.Label(self, padding=(8, 0),
                         text="The Baofeng CPS cannot read this firmware. This program talks to Open25 on the same cable.")
        note.pack(fill="x")

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, padx=8, pady=8)
        self.radio_tab = ttk.Frame(self.book, padding=12)
        self.ch_tab = ttk.Frame(self.book, padding=8)
        self.zone_tab = ttk.Frame(self.book, padding=8)
        self.ct_tab = ttk.Frame(self.book, padding=8)
        self.page_tab = ttk.Frame(self.book, padding=12)
        self.book.add(self.radio_tab, text="Radio")
        self.book.add(self.ch_tab, text="Channels")
        self.book.add(self.zone_tab, text="Zones")
        self.book.add(self.ct_tab, text="Contacts")
        self.book.add(self.page_tab, text="Fire page")
        self._build_radio()
        self._build_channels()
        self._build_zones()
        self._build_contacts()
        self._build_page()

    def _build_radio(self):
        ttk.Label(self.radio_tab, text="Radio name").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar()
        ttk.Entry(self.radio_tab, textvariable=self.name_var, width=24).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Label(self.radio_tab, text="DMR ID").grid(row=1, column=0, sticky="w")
        self.id_var = tk.StringVar()
        ttk.Entry(self.radio_tab, textvariable=self.id_var, width=24).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Label(self.radio_tab, text="Intro line 1").grid(row=2, column=0, sticky="w")
        self.boot1 = tk.StringVar()
        ttk.Entry(self.radio_tab, textvariable=self.boot1, width=24).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(self.radio_tab, text="Intro line 2").grid(row=3, column=0, sticky="w")
        self.boot2 = tk.StringVar()
        ttk.Entry(self.radio_tab, textvariable=self.boot2, width=24).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Label(self.radio_tab, text="Group hang, seconds").grid(row=4, column=0, sticky="w")
        self.hang_g = tk.StringVar()
        ttk.Entry(self.radio_tab, textvariable=self.hang_g, width=24).grid(row=4, column=1, sticky="w", pady=4)
        ttk.Label(self.radio_tab, text="Private hang, seconds").grid(row=5, column=0, sticky="w")
        self.hang_p = tk.StringVar()
        ttk.Entry(self.radio_tab, textvariable=self.hang_p, width=24).grid(row=5, column=1, sticky="w", pady=4)
        ttk.Label(self.radio_tab, wraplength=640, justify="left",
                  text="The name and DMR ID go out on the air. Intro lines show at power on. "
                       "Hang time is how long a digital call stays open after the other radio stops; "
                       "leave it blank to keep the radio's own time. "
                       "Squelch, backlight, key beeps, and the radio-wide transmit time-out "
                       "stay on the radio under Settings.").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(12, 0))

    def _build_channels(self):
        bar = ttk.Frame(self.ch_tab)
        bar.pack(fill="x")
        ttk.Button(bar, text="Edit", command=self.edit_channel).pack(side="left")
        ttk.Button(bar, text="Add", command=self.add_channel).pack(side="left", padx=4)
        ttk.Button(bar, text="Delete", command=self.delete_channel).pack(side="left")
        cols = ("num", "name", "rx", "tx", "mode", "tone", "page", "cc", "slot", "contact")
        self.ch_tree = ttk.Treeview(self.ch_tab, columns=cols, show="headings", selectmode="browse")
        headings = ("#", "Name", "RX MHz", "TX MHz", "Mode", "RX PL", "Page", "CC", "Slot", "Contact")
        widths = (50, 150, 90, 90, 60, 70, 80, 40, 40, 80)
        for col, title, width in zip(cols, headings, widths):
            self.ch_tree.heading(col, text=title)
            self.ch_tree.column(col, width=width, anchor="w")
        self.ch_tree.pack(fill="both", expand=True, pady=(8, 0))
        self.ch_tree.bind("<Double-1>", lambda _e: self.edit_channel())

    def _build_zones(self):
        body = ttk.Frame(self.zone_tab)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="y")
        self.zone_list = tk.Listbox(left, width=28, exportselection=False)
        self.zone_list.pack(fill="y", expand=True)
        self.zone_list.bind("<<ListboxSelect>>", lambda _e: self.show_zone())
        zbar = ttk.Frame(left)
        zbar.pack(fill="x", pady=4)
        ttk.Button(zbar, text="Add", command=self.add_zone).pack(side="left")
        ttk.Button(zbar, text="Delete", command=self.delete_zone).pack(side="left", padx=4)
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        ttk.Label(right, text="Zone name").pack(anchor="w")
        self.zone_name = tk.StringVar()
        ttk.Entry(right, textvariable=self.zone_name, width=24).pack(anchor="w", pady=(0, 8))
        self.zone_name.trace_add("write", lambda *_a: self.store_zone_name())
        self.zone_members = tk.Listbox(right, exportselection=False)
        self.zone_members.pack(fill="both", expand=True)
        mbar = ttk.Frame(right)
        mbar.pack(fill="x", pady=4)
        ttk.Button(mbar, text="Add channel", command=self.add_zone_channel).pack(side="left")
        ttk.Button(mbar, text="Remove", command=self.remove_zone_channel).pack(side="left", padx=4)

    def _build_contacts(self):
        bar = ttk.Frame(self.ct_tab)
        bar.pack(fill="x")
        ttk.Button(bar, text="Edit", command=self.edit_contact).pack(side="left")
        ttk.Button(bar, text="Add", command=self.add_contact).pack(side="left", padx=4)
        ttk.Button(bar, text="Delete", command=self.delete_contact).pack(side="left")
        cols = ("num", "name", "id", "kind")
        self.ct_tree = ttk.Treeview(self.ct_tab, columns=cols, show="headings", selectmode="browse")
        for col, title, width in zip(cols, ("#", "Name", "ID", "Type"), (50, 220, 120, 100)):
            self.ct_tree.heading(col, text=title)
            self.ct_tree.column(col, width=width, anchor="w")
        self.ct_tree.pack(fill="both", expand=True, pady=(8, 0))
        self.ct_tree.bind("<Double-1>", lambda _e: self.edit_contact())

    def _build_page(self):
        self.page_note = ttk.Label(self.page_tab, wraplength=860)
        self.page_note.pack(anchor="w", pady=(0, 8))
        self.page_on = tk.BooleanVar()
        ttk.Checkbutton(self.page_tab, text="Monitor on (listen for the tones on every FM channel)",
                        variable=self.page_on).pack(anchor="w")
        grid = ttk.Frame(self.page_tab)
        grid.pack(anchor="w", pady=8)
        ttk.Label(grid, text="Slot").grid(row=0, column=0, padx=4)
        ttk.Label(grid, text="Type").grid(row=0, column=1, padx=4)
        ttk.Label(grid, text="First Hz").grid(row=0, column=2, padx=4)
        ttk.Label(grid, text="Second Hz").grid(row=0, column=3, padx=4)
        self.page_kind = []
        self.page_a = []
        self.page_b = []
        for i in range(PAGE_SLOTS):
            ttk.Label(grid, text=str(i + 1)).grid(row=i + 1, column=0, sticky="w", padx=4, pady=2)
            kind = ttk.Combobox(grid, width=10, state="readonly", values=("Off", "2-tone", "Long"))
            kind.grid(row=i + 1, column=1, padx=4, pady=2)
            kind.set("Off")
            a = ttk.Entry(grid, width=10)
            b = ttk.Entry(grid, width=10)
            a.grid(row=i + 1, column=2, padx=4)
            b.grid(row=i + 1, column=3, padx=4)
            self.page_kind.append(kind)
            self.page_a.append(a)
            self.page_b.append(b)
        ttk.Label(self.page_tab, wraplength=860,
                  text="Example: type 2-tone, first 732, second 1985. Long uses only the first tone. "
                       "Tones are 250 to 3500 Hz. A two-tone page is about 1 second, then about 3.").pack(anchor="w")

    def refresh_ports(self):
        ports = com_ports()
        self.port["values"] = ports
        if ports and not self.port.get():
            self.port.set(ports[0])
        if not ports:
            self.status.configure(text="No COM port found. Plug in the programming cable.")

    def set_busy(self, busy, text):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.read_btn.configure(state=state)
        self.write_btn.configure(state=state)
        self.open_btn.configure(state=state)
        self.save_btn.configure(state=state)
        self.status.configure(text=text)

    def unsaved(self):
        if not self.loaded:
            return False
        try:
            self.collect_form()
            page = self.collect_page() if self.page_supported else None
        except CpsError:
            return True
        return bool(self.changed_spans()) or (page is not None and page != self.page_orig)

    def save_file(self):
        if self.busy:
            return
        if not self.loaded:
            messagebox.showerror("Open25 CPS", "Read the radio or open a codeplug first.")
            return
        try:
            self.collect_form()
            page = self.collect_page() if self.page_supported else None
            if page is not None:
                self.page = page
            doc = pack_codeplug(self.general, self.bitmaps, self.channels, self.zone_bitmap,
                                self.zones, self.contacts, page, self.boot,
                                self.kv if self.kv_loaded else None)
        except CpsError as exc:
            messagebox.showerror("Open25 CPS", str(exc))
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Save codeplug", defaultextension=".o25cp",
            filetypes=[("Open25 codeplug", "*.o25cp"), ("All files", "*.*")],
            initialfile=os.path.basename(self.codeplug_path) if self.codeplug_path else "codeplug.o25cp")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(doc, handle, indent=2)
                handle.write("\n")
        except OSError as exc:
            messagebox.showerror("Open25 CPS", f"Could not save the codeplug. {exc}")
            return
        self.codeplug_path = path
        self.status.configure(text=f"Saved {os.path.basename(path)}.")

    def open_file(self):
        if self.busy:
            return
        if self.unsaved() and not messagebox.askyesno(
                "Open25 CPS", "Replace the codeplug on screen? It has not been written to the radio."):
            return
        path = filedialog.askopenfilename(
            parent=self, title="Open codeplug",
            filetypes=[("Open25 codeplug", "*.o25cp"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as handle:
                doc = json.load(handle)
            loaded = unpack_codeplug(doc)
        except (OSError, json.JSONDecodeError, CpsError, KeyError, TypeError, ValueError) as exc:
            messagebox.showerror("Open25 CPS", f"Could not open that codeplug. {exc}")
            return
        *rest, boot, kv = loaded
        self._install(*rest, from_stock=True, boot=boot, kv=kv)
        if self.page_supported:
            self.page_orig = None
        self.codeplug_path = path
        name = os.path.basename(path)
        zones = len(self.zones)
        zone_word = "zone" if zones == 1 else "zones"
        text = (f"Opened {name}: {len(self.channels)} channels, {zones} {zone_word}, "
                f"{len(self.contacts)} contacts. Press Write radio to send it.")
        self.status.configure(text=text)

    def read_radio(self):
        if self.busy:
            return
        name = self.port.get()
        if not name:
            messagebox.showerror("Open25 CPS", "Choose the programming cable's COM port.")
            return
        self.set_busy(True, f"Reading {name}…")

        def work():
            try:
                radio = Session(name)
            except CpsError as exc:
                self.jobs.put(("error", str(exc)))
                return
            try:
                radio.open_programming(False)
                general = bytearray(radio.read_mem(0xE0, 40))
                bitmaps = []
                for bank in range(BANKS):
                    bitmaps.append(bytearray(radio.read_mem(bank_bitmap_addr(bank), 16)))
                    self.jobs.put(("status", f"Reading channel bank {bank + 1} of {BANKS}…"))
                channels = {}
                for bank, bitmap in enumerate(bitmaps):
                    for index in range(CH_PER_BANK):
                        if not bit_get(bitmap, index):
                            continue
                        number = bank * CH_PER_BANK + index + 1
                        channels[number] = bytearray(radio.read_mem(channel_addr(number), CH_SIZE))
                self.jobs.put(("status", "Reading zones…"))
                zone_bitmap = bytearray(radio.read_mem(0x8010, 32))
                zones = {}
                for slot in range(ZONES):
                    if bit_get(zone_bitmap, slot):
                        zones[slot] = bytearray(radio.read_mem(0x8030 + slot * ZONE_SIZE, ZONE_SIZE))
                self.jobs.put(("status", "Reading contacts…"))
                contacts = {}
                blob = radio.read_mem(0x20000 + 0x87620, CONTACTS * CONTACT_SIZE)
                for n in range(1, CONTACTS + 1):
                    raw = bytearray(blob[(n - 1) * CONTACT_SIZE:n * CONTACT_SIZE])
                    if raw[0] not in (0, 0xFF) and raw[0x14] != 0xFF:
                        contacts[n] = raw
                self.jobs.put(("status", "Reading radio settings…"))
                boot = bytearray(radio.read_mem(BOOT_ADDR, BOOT_SIZE))
                kv = bytearray(radio.read_mem(KV_ADDR, KV_SIZE))
                self.jobs.put(("status", "Reading fire page…"))
                page = radio.read_page()
                open_count = len(channels)
                from_stock = False
                self.jobs.put(("status", "Reading the Baofeng codeplug stored in the radio…"))
                try:
                    stock = radio.read_stock(
                        lambda page: self.jobs.put(("status",
                            f"Reading the Baofeng codeplug, page {page + 1} of {STOCK_PAGES}…")))
                except CpsError:
                    stock = None
                if stock:
                    brought = convert_stock(stock, general)
                    if brought and (len(brought["channels"]) > open_count or is_starter(channels, contacts)):
                        general = brought["general"]
                        bitmaps = brought["bitmaps"]
                        channels = brought["channels"]
                        zone_bitmap = brought["zone_bitmap"]
                        zones = brought["zones"]
                        contacts = brought["contacts"]
                        from_stock = True
                radio.close_programming()
                self.jobs.put(("loaded", general, bitmaps, channels, zone_bitmap, zones, contacts, page, boot, kv,
                               from_stock, open_count))
            except CpsError as exc:
                self.jobs.put(("error", str(exc)))
            finally:
                radio.close()

        threading.Thread(target=work, daemon=True).start()

    def write_radio(self):
        if self.busy or not self.loaded:
            if not self.loaded:
                messagebox.showerror("Open25 CPS", "Read the radio or open a codeplug before writing.")
            return
        if not messagebox.askyesno("Open25 CPS", "Write these changes to the radio?"):
            return
        try:
            self.collect_form()
            spans = self.changed_spans()
            page = self.collect_page() if self.page_supported else None
            page_changed = page is not None and page != self.page_orig
        except CpsError as exc:
            messagebox.showerror("Open25 CPS", str(exc))
            return
        if not spans and not page_changed:
            self.status.configure(text="Nothing has changed.")
            return
        name = self.port.get()
        self.set_busy(True, "Writing…")

        def work():
            try:
                radio = Session(name)
            except CpsError as exc:
                self.jobs.put(("error", str(exc)))
                return
            try:
                radio.open_programming(True)
                if spans:
                    radio.write_changes(spans, lambda i, n: self.jobs.put(("status", f"Writing sector {i} of {n}…")))
                if page_changed:
                    self.jobs.put(("status", "Writing fire page…"))
                    radio.write_page(page)
                radio.close_programming()
                self.jobs.put(("written", page if page_changed else None))
            except CpsError as exc:
                self.jobs.put(("error", str(exc)))
            finally:
                radio.close()

        threading.Thread(target=work, daemon=True).start()

    def collect_form(self):
        put_name(self.general, self.name_var.get().strip(), 8)
        ident = self.id_var.get().strip() or "0"
        if not ident.isdigit():
            raise CpsError("DMR ID must be a number")
        self.general[8:12] = encode_id(int(ident))
        self.general[0x18] = parse_hang(self.hang_g.get(), "Group hang")
        self.general[0x19] = parse_hang(self.hang_p.get(), "Private hang")
        line = bytearray(16)
        put_name(line, self.boot1.get().strip(), 16)
        self.boot[:16] = line
        put_name(line, self.boot2.get().strip(), 16)
        self.boot[16:] = line
        self.store_zone_name()

    def collect_page(self):
        kinds = {"Off": 0, "2-tone": 1, "Long": 2}
        slots = []
        for i in range(PAGE_SLOTS):
            kind = kinds.get(self.page_kind[i].get(), 0)
            a = self._hz(self.page_a[i].get(), f"Slot {i + 1} first tone")
            b = self._hz(self.page_b[i].get(), f"Slot {i + 1} second tone")
            if kind == 0:
                a = b = 0
            elif kind == 2:
                if not a:
                    raise CpsError(f"Slot {i + 1} needs a first tone")
                b = 0
            elif not a or not b:
                raise CpsError(f"Slot {i + 1} needs both tones")
            slots.append({"kind": kind, "a": a, "b": b})
        return {"on": bool(self.page_on.get()), "audio": 0, "slots": slots}

    def _hz(self, text, label):
        text = text.strip()
        if not text:
            return 0
        if not text.isdigit():
            raise CpsError(f"{label} must be a whole number of Hz")
        hz = int(text)
        if hz < 250 or hz > 3500:
            raise CpsError(f"{label} must be 250 to 3500 Hz")
        return hz

    def changed_spans(self):
        spans = []
        if bytes(self.general) != self.general_orig:
            spans.append((0xE0, bytes(self.general)))
        for bank, (now, orig) in enumerate(zip(self.bitmaps, self.bitmaps_orig)):
            if bytes(now) != orig:
                spans.append((bank_bitmap_addr(bank), bytes(now)))
        for number, raw in self.channels.items():
            if bytes(raw) != self.channels_orig.get(number, b""):
                spans.append((channel_addr(number), bytes(raw)))
        if bytes(self.zone_bitmap) != self.zone_bitmap_orig:
            spans.append((0x8010, bytes(self.zone_bitmap)))
        for slot, raw in self.zones.items():
            if bytes(raw) != self.zones_orig.get(slot, b""):
                spans.append((0x8030 + slot * ZONE_SIZE, bytes(raw)))
        for number, raw in self.contacts.items():
            if bytes(raw) != self.contacts_orig.get(number, b""):
                spans.append((contact_addr(number), bytes(raw)))
        if bytes(self.boot) != self.boot_orig:
            spans.append((BOOT_ADDR, bytes(self.boot)))
        if self.kv_loaded and bytes(self.kv) != self.kv_orig:
            spans.append((KV_ADDR, bytes(self.kv)))
        return spans

    def _poll(self):
        try:
            while True:
                item = self.jobs.get_nowait()
                kind = item[0]
                if kind == "status":
                    self.status.configure(text=item[1])
                elif kind == "error":
                    self.set_busy(False, "Read or write failed.")
                    messagebox.showerror("Open25 CPS", item[1])
                elif kind == "loaded":
                    _k, general, bitmaps, channels, zone_bitmap, zones, contacts, page, boot, kv, from_stock, open_count = item
                    self._install(general, bitmaps, channels, zone_bitmap, zones, contacts, page, from_stock, boot, kv)
                    zone_word = "zone" if len(zones) == 1 else "zones"
                    if from_stock:
                        text = (f"Brought in {len(channels)} channels, {len(zones)} {zone_word}, "
                                f"{len(contacts)} contacts from the Baofeng codeplug. "
                                f"Open25 only had {open_count}. Press Write radio to keep them.")
                    else:
                        text = (f"Read {len(channels)} channels, {len(zones)} {zone_word}, "
                                f"{len(contacts)} contacts from Open25.")
                        if not self.page_supported:
                            text += " Tones are still set on the radio under Tools > Fire page."
                    self.set_busy(False, text)
                elif kind == "written":
                    self._mark_saved(item[1])
                    self.set_busy(False, "Written. The radio reloads the codeplug when the session ends.")
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _install(self, general, bitmaps, channels, zone_bitmap, zones, contacts, page, from_stock=False,
                 boot=None, kv=None):
        self.loaded = True
        self.general = general
        self.bitmaps = bitmaps
        self.channels = channels
        self.zone_bitmap = zone_bitmap
        self.zones = zones
        self.contacts = contacts
        if from_stock:
            self.general_orig = bytes(len(general))
            self.bitmaps_orig = [bytes(len(b)) for b in bitmaps]
            self.channels_orig = {}
            self.zone_bitmap_orig = bytes(len(zone_bitmap))
            self.zones_orig = {}
            self.contacts_orig = {}
            self.boot_orig = bytes(BOOT_SIZE)
        else:
            self.general_orig = bytes(general)
            self.bitmaps_orig = [bytes(b) for b in bitmaps]
            self.channels_orig = {n: bytes(r) for n, r in channels.items()}
            self.zone_bitmap_orig = bytes(zone_bitmap)
            self.zones_orig = {n: bytes(r) for n, r in zones.items()}
            self.contacts_orig = {n: bytes(r) for n, r in contacts.items()}
            self.boot_orig = bytes(boot) if boot is not None else bytes(self.boot)
        if boot is not None:
            self.boot = bytearray(boot)
        if kv is not None:
            self.kv = bytearray(kv)
            self.kv_loaded = kv_info(self.kv)[0] in ("valid", "empty")
        else:
            self.kv = bytearray(b"\xff" * KV_SIZE)
            self.kv_loaded = False
        self.tags = tags_in(self.kv) if self.kv_loaded else {}
        self.kv_orig = bytes(self.kv)
        self.name_var.set(name_of(general, 8))
        self.id_var.set(str(decode_id(general[8:12])))
        self.boot1.set(name_of(self.boot, 16))
        self.boot2.set(name_of(self.boot[16:], 16))
        self.hang_g.set(hang_text(general[0x18]) if len(general) > 0x19 else "")
        self.hang_p.set(hang_text(general[0x19]) if len(general) > 0x19 else "")
        self.page_supported = page is not None
        if page is None:
            page = {"on": False, "audio": 0, "slots": [{"kind": 0, "a": 0, "b": 0} for _ in range(PAGE_SLOTS)]}
        self.page = page
        self.page_orig = {"on": page["on"], "audio": page.get("audio", 0),
                          "slots": [dict(s) for s in page["slots"]]} if self.page_supported else None
        self._fill_page()
        self.fill_channels()
        self.fill_zones()
        self.fill_contacts()
        state = "normal" if self.page_supported else "disabled"
        for kind, a, b in zip(self.page_kind, self.page_a, self.page_b):
            kind.configure(state="readonly" if self.page_supported else "disabled")
            a.configure(state=state)
            b.configure(state=state)
        if self.page_supported:
            self.page_note.configure(
                text="These tones are used on every FM channel. Set each channel to Monitor or Selective call.")
        else:
            self.page_note.configure(text="This radio answered the codeplug, but not fire-page programming. "
                                          "Load the Open25 firmware from this project, then read again. "
                                          "Until then, set tones on the radio under Tools > Fire page.")

    def _mark_saved(self, page):
        self.general_orig = bytes(self.general)
        self.bitmaps_orig = [bytes(b) for b in self.bitmaps]
        self.channels_orig = {n: bytes(r) for n, r in self.channels.items()}
        self.zone_bitmap_orig = bytes(self.zone_bitmap)
        self.zones_orig = {n: bytes(r) for n, r in self.zones.items()}
        self.contacts_orig = {n: bytes(r) for n, r in self.contacts.items()}
        self.boot_orig = bytes(self.boot)
        self.kv_orig = bytes(self.kv)
        if page is not None:
            self.page_orig = page

    def _fill_page(self):
        names = {0: "Off", 1: "2-tone", 2: "Long"}
        self.page_on.set(self.page["on"])
        for i, slot in enumerate(self.page["slots"]):
            self.page_kind[i].set(names.get(slot["kind"], "Off"))
            self.page_a[i].delete(0, "end")
            self.page_b[i].delete(0, "end")
            if slot["a"]:
                self.page_a[i].insert(0, str(slot["a"]))
            if slot["b"]:
                self.page_b[i].insert(0, str(slot["b"]))

    def fill_channels(self):
        self.ch_tree.delete(*self.ch_tree.get_children())
        for number in sorted(self.channels):
            if not self.channel_used(number):
                continue
            view = channel_view(number, self.channels[number])
            shown = air_name(tag_parse(self.tags.get(number, b"")), self.channels[number])
            if shown:
                view["mode"] = shown
            contact = view["contact"]
            if contact.isdigit() and int(contact) in self.contacts:
                contact = name_of(self.contacts[int(contact)]) or contact
            self.ch_tree.insert("", "end", iid=str(number), values=(
                view["number"], view["name"], view["rx"], view["tx"], view["mode"], view["tone"], view["page"],
                view["cc"], view["slot"], contact))

    def channel_used(self, number):
        index = (number - 1) % CH_PER_BANK
        bank = (number - 1) // CH_PER_BANK
        return bit_get(self.bitmaps[bank], index) == 1

    def selected_channel(self):
        sel = self.ch_tree.selection()
        if not sel:
            return None
        return int(sel[0])

    def edit_channel(self):
        number = self.selected_channel()
        if number is None:
            return
        self._channel_dialog(number, self.channels[number])

    def add_channel(self):
        if not self.loaded:
            messagebox.showerror("Open25 CPS", "Read the radio or open a codeplug first.")
            return
        for number in range(1, BANKS * CH_PER_BANK + 1):
            if not self.channel_used(number):
                raw = blank_channel()
                put_name(raw, f"Channel {number}")
                self.channels[number] = raw
                self.channels_orig.setdefault(number, b"")
                bit_set(self.bitmaps[(number - 1) // CH_PER_BANK], (number - 1) % CH_PER_BANK, True)
                self.fill_channels()
                self.ch_tree.selection_set(str(number))
                self._channel_dialog(number, raw)
                return
        messagebox.showerror("Open25 CPS", "All 1024 channels are in use.")

    def delete_channel(self):
        number = self.selected_channel()
        if number is None:
            return
        if not messagebox.askyesno("Open25 CPS", f"Remove channel {number}?"):
            return
        bit_set(self.bitmaps[(number - 1) // CH_PER_BANK], (number - 1) % CH_PER_BANK, False)
        if self.kv_loaded and number in self.tags:
            self.kv = kv_apply(self.kv, tag_key(number), None)
            self.tags.pop(number, None)
        self.fill_channels()

    def _channel_dialog(self, number, raw):
        dlg = tk.Toplevel(self)
        dlg.title(f"Channel {number}")
        dlg.transient(self)
        dlg.grab_set()
        dlg.geometry("540x560")
        book = ttk.Notebook(dlg)
        book.pack(fill="both", expand=True, padx=8, pady=8)
        basic = ttk.Frame(book, padding=8)
        tones = ttk.Frame(book, padding=8)
        digital = ttk.Frame(book, padding=8)
        book.add(basic, text="Channel")
        book.add(tones, text="PL tones")
        book.add(digital, text="Digital")

        def entry(parent, row, label, value):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=value)
            ttk.Entry(parent, textvariable=var, width=24).grid(row=row, column=1, sticky="w", padx=(8, 0))
            return var

        def check(parent, row, label, on):
            var = tk.BooleanVar(value=on)
            ttk.Checkbutton(parent, text=label, variable=var).grid(row=row, column=0, columnspan=2, sticky="w", pady=2)
            return var

        name = entry(basic, 0, "Name", name_of(raw))
        rx = entry(basic, 1, "RX MHz", mhz_text(decode_freq(raw[0x10:0x14])))
        tx = entry(basic, 2, "TX MHz", mhz_text(decode_freq(raw[0x14:0x18])))
        tag = tag_parse(self.tags.get(number, b""))
        shown = air_name(tag, raw)
        ttk.Label(basic, text="Mode").grid(row=3, column=0, sticky="w", pady=3)
        mode_var = tk.StringVar(value=shown or ("DMR" if raw[0x18] == 1 else "FM"))
        ttk.Combobox(basic, textvariable=mode_var, values=("FM", "DMR", "P25", "NXDN"), width=21,
                     state="readonly").grid(row=3, column=1, sticky="w", padx=(8, 0))
        power = raw[0x19]
        ttk.Label(basic, text="Power").grid(row=4, column=0, sticky="w", pady=3)
        power_var = tk.StringVar(value="Master" if power == 0 or power > 10 else str(power))
        ttk.Combobox(basic, textvariable=power_var, state="readonly", width=21,
                     values=("Master",) + tuple(str(i) for i in range(1, 11))).grid(
            row=4, column=1, sticky="w", padx=(8, 0))
        tot = entry(basic, 5, "Time-out, seconds", str(raw[0x1B] * 15))
        wide = check(basic, 6, "25 kHz (clear for 12.5 kHz)", bool(raw[0x33] & 0x02))
        rx_only_now = not bool(tag["flags"] & TAG_TX) if shown else bool(raw[0x33] & 0x04)
        rxonly = check(basic, 7, "Receive only", rx_only_now)
        scan_skip = check(basic, 8, "Skip this channel while scanning", bool(raw[0x33] & 0x20))
        no_eco = check(basic, 9, "Battery saver off on this channel", bool(raw[0x26] & 0x20))
        ttk.Label(basic, text="Page").grid(row=10, column=0, sticky="w", pady=3)
        page_var = tk.StringVar(value="Selective call" if raw[0x33] & 0x08 else "Monitor")
        ttk.Combobox(basic, textvariable=page_var, values=("Monitor", "Selective call"), width=21,
                     state="readonly").grid(row=10, column=1, sticky="w", padx=(8, 0))
        p25_rx_v, p25_tx_v, p25_sel = p25_decode(tag["params"] if shown == "P25" else b"")
        nx_rate, nx_rx, nx_tx, nx_sel = nxdn_decode(tag["params"] if shown == "NXDN" else b"")
        air = ttk.Frame(basic)
        air.grid(row=11, column=0, columnspan=2, sticky="w", pady=(8, 0))
        p25_box = ttk.Frame(air)
        p25_rx = entry(p25_box, 0, "RX NAC", nac_text(p25_rx_v))
        p25_tx = entry(p25_box, 1, "TX NAC", nac_text(p25_tx_v))
        ttk.Label(p25_box, text="Squelch").grid(row=2, column=0, sticky="w", pady=3)
        p25_sq = tk.StringVar(value="Selective" if p25_sel else "Normal")
        ttk.Combobox(p25_box, textvariable=p25_sq, values=("Normal", "Selective"), width=21,
                     state="readonly").grid(row=2, column=1, sticky="w", padx=(8, 0))
        ttk.Label(p25_box, wraplength=460, text="293 is the usual NAC. F7E hears every NAC. "
                  "The contact number on Digital is the talkgroup.").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        nx_box = ttk.Frame(air)
        ttk.Label(nx_box, text="Rate").grid(row=0, column=0, sticky="w", pady=3)
        nx_rate_var = tk.StringVar(value="9600 bit/s" if nx_rate else "4800 bit/s")
        ttk.Combobox(nx_box, textvariable=nx_rate_var, values=("9600 bit/s", "4800 bit/s"), width=21,
                     state="readonly").grid(row=0, column=1, sticky="w", padx=(8, 0))
        nx_rx_var = entry(nx_box, 1, "RX RAN", str(nx_rx))
        nx_tx_var = entry(nx_box, 2, "TX RAN", str(nx_tx))
        ttk.Label(nx_box, text="Squelch").grid(row=3, column=0, sticky="w", pady=3)
        nx_sq = tk.StringVar(value="Selective" if nx_sel else "RAN")
        ttk.Combobox(nx_box, textvariable=nx_sq, values=("RAN", "Selective"), width=21,
                     state="readonly").grid(row=3, column=1, sticky="w", padx=(8, 0))
        ttk.Label(nx_box, wraplength=460, text="RAN 0 hears every RAN. The contact number on Digital is the talkgroup. "
                  "A channel DMR ID, when it fits, is this radio's NXDN ID.").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))

        def show_air(*_a):
            p25_box.grid_remove()
            nx_box.grid_remove()
            if mode_var.get() == "P25":
                p25_box.grid(row=0, column=0, sticky="w")
            elif mode_var.get() == "NXDN":
                nx_box.grid(row=0, column=0, sticky="w")
        mode_var.trace_add("write", show_air)
        show_air()
        ttk.Label(basic, wraplength=460, text="Power 1 is lowest and 10 is highest. Master uses the radio's power. "
                  "Time-out 0 uses the radio's. Monitor plays an FM channel and still alerts.").grid(
            row=12, column=0, columnspan=2, sticky="w", pady=(8, 0))

        rx_tone = entry(tones, 0, "RX PL", tone_text(raw[0x20:0x22]))
        tx_tone = entry(tones, 1, "TX PL", tone_text(raw[0x22:0x24]))
        burst = check(tones, 2, "1750 Hz burst when the PTT is pressed", raw[0x2A] != 0xFF and bool(raw[0x2A] & 0x40))
        vox = check(tones, 3, "VOX allowed on this channel", bool(raw[0x33] & 0x40))
        ttk.Label(tones, wraplength=460,
                  text="CTCSS is the frequency, such as 67.0 or 100.0. DCS is D and three octal digits, "
                       "such as D023. Add I for an inverted code, D023I. Leave a box blank for no tone.").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

        cc = entry(digital, 0, "Color code", str(raw[0x2C] & 0x0F))
        ttk.Label(digital, text="Timeslot").grid(row=1, column=0, sticky="w", pady=3)
        slot_var = tk.StringVar(value="2" if raw[0x31] & 0x40 else "1")
        ttk.Combobox(digital, textvariable=slot_var, values=("1", "2"), width=21, state="readonly").grid(
            row=1, column=1, sticky="w", padx=(8, 0))
        contact = entry(digital, 2, "Contact #", str(int.from_bytes(raw[0x2E:0x30], "little") or ""))
        listen = entry(digital, 3, "RX group #", str(raw[0x2B] or ""))
        own = ""
        if raw[0x26] & 0x80:
            own = str((raw[0x27] << 16) | (raw[0x28] << 8) | raw[0x29])
        dmr_id = entry(digital, 4, "Channel DMR ID", own)
        dmo = check(digital, 5, "Direct mode even when RX and TX differ", bool(raw[0x26] & 0x04))
        no_beep = check(digital, 6, "No talk-permit or call-end beeps", bool(raw[0x26] & 0x40))
        alias1 = check(digital, 7, "Send the radio name on slot 1", bool(raw[0x30] & 0x02))
        alias2 = check(digital, 8, "Send the radio name on slot 2", bool(raw[0x30] & 0x08))
        gps1 = check(digital, 9, "Send position on slot 1", bool(raw[0x30] & 0x01))
        gps2 = check(digital, 10, "Send position on slot 2", bool(raw[0x30] & 0x04))
        ttk.Label(digital, wraplength=460, text="Contact and RX group are numbers from the Contacts list. "
                  "For P25 and NXDN the contact is the talkgroup. "
                  "Leave the channel DMR ID blank to use the radio's ID. Direct mode is talkaround on P25.").grid(
            row=11, column=0, columnspan=2, sticky="w", pady=(8, 0))

        def save():
            try:
                mode = mode_var.get()
                if mode in ("P25", "NXDN") and not self.kv_loaded:
                    raise CpsError("Read the radio before setting P25 or NXDN, so the other settings stored with them stay.")
                ran_rx = int(nx_rx_var.get() or "0")
                ran_tx = int(nx_tx_var.get() or "0")
                if mode == "NXDN" and (not 0 <= ran_rx <= 63 or not 0 <= ran_tx <= 63):
                    raise CpsError("RAN is 0 to 63. 0 on receive hears every RAN.")
                apply_channel_form(raw, {
                    "name": name.get(), "rx": rx.get(), "tx": tx.get(), "mode": mode,
                    "power": 0 if power_var.get() == "Master" else int(power_var.get()),
                    "cc": cc.get() or "0", "slot": slot_var.get(), "contact": contact.get(),
                    "wide": wide.get(), "rxonly": rxonly.get(), "selective": page_var.get() == "Selective call",
                    "rx_tone": rx_tone.get(), "tx_tone": tx_tone.get(), "tot": tot.get() or "0",
                    "listen": listen.get(), "dmr_id": dmr_id.get(), "vox": vox.get(), "burst": burst.get(),
                    "scan_skip": scan_skip.get(), "no_eco": no_eco.get(), "no_beep": no_beep.get(),
                    "dmo": dmo.get(), "alias1": alias1.get(), "alias2": alias2.get(),
                    "gps1": gps1.get(), "gps2": gps2.get(),
                })
                if mode in ("P25", "NXDN") or number in self.tags:
                    self.kv = commit_mode_tag(
                        self.kv, number, raw, mode, rxonly.get(),
                        (parse_nac(p25_rx.get(), "RX NAC"), parse_nac(p25_tx.get(), "TX NAC"),
                         p25_sq.get() == "Selective"),
                        (nx_rate_var.get().startswith("9600"), ran_rx, ran_tx, nx_sq.get() == "Selective"))
                    self.kv_loaded = True
                    self.tags = tags_in(self.kv)
            except (CpsError, ValueError) as exc:
                messagebox.showerror("Open25 CPS", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.fill_channels()
            self.ch_tree.selection_set(str(number))

        bar = ttk.Frame(dlg)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="OK", command=save).pack(side="right")
        dlg.bind("<Return>", lambda _e: save())

    def fill_zones(self):
        self.zone_list.delete(0, "end")
        self._zone_slots = [s for s in range(ZONES) if bit_get(self.zone_bitmap, s)]
        for slot in self._zone_slots:
            self.zone_list.insert("end", name_of(self.zones[slot]) or f"Zone {slot + 1}")
        if self._zone_slots:
            self.zone_list.selection_set(0)
            self.show_zone()
        else:
            self.zone_members.delete(0, "end")

    def current_zone(self):
        if not getattr(self, "_zone_slots", None):
            return None
        sel = self.zone_list.curselection()
        if not sel:
            return None
        return self._zone_slots[sel[0]]

    def show_zone(self):
        slot = self.current_zone()
        self.zone_members.delete(0, "end")
        if slot is None:
            return
        self._zone_lock = True
        self.zone_name.set(name_of(self.zones[slot]))
        self._zone_lock = False
        for n in zone_channels(self.zones[slot]):
            label = name_of(self.channels[n]) if n in self.channels else ""
            self.zone_members.insert("end", f"{n}  {label}".rstrip())

    def store_zone_name(self):
        slot = self.current_zone()
        if slot is None or not self.loaded or getattr(self, "_zone_lock", False):
            return
        put_name(self.zones[slot], self.zone_name.get())
        index = self.zone_list.curselection()
        if index:
            self.zone_list.delete(index[0])
            self.zone_list.insert(index[0], self.zone_name.get() or f"Zone {slot + 1}")
            self.zone_list.selection_set(index[0])

    def add_zone(self):
        if not self.loaded:
            messagebox.showerror("Open25 CPS", "Read the radio or open a codeplug first.")
            return
        for slot in range(ZONES):
            if not bit_get(self.zone_bitmap, slot):
                raw = blank_zone()
                put_name(raw, f"Zone {slot + 1}")
                self.zones[slot] = raw
                self.zones_orig.setdefault(slot, b"")
                bit_set(self.zone_bitmap, slot, True)
                self.fill_zones()
                return
        messagebox.showerror("Open25 CPS", "All 68 zones are in use.")

    def delete_zone(self):
        slot = self.current_zone()
        if slot is None:
            return
        bit_set(self.zone_bitmap, slot, False)
        self.fill_zones()

    def add_zone_channel(self):
        slot = self.current_zone()
        if slot is None:
            return
        numbers = [n for n in sorted(self.channels) if self.channel_used(n)]
        if not numbers:
            messagebox.showerror("Open25 CPS", "Add a channel first.")
            return
        dlg = tk.Toplevel(self)
        dlg.title("Add channel to zone")
        dlg.transient(self)
        labels = [f"{n}  {name_of(self.channels[n])}" for n in numbers]
        box = ttk.Combobox(dlg, values=labels, state="readonly", width=32)
        box.grid(row=0, column=0, padx=8, pady=8)
        box.current(0)

        def save():
            pick = box.current()
            if pick < 0:
                return
            members = zone_channels(self.zones[slot])
            members.append(numbers[pick])
            try:
                put_zone_channels(self.zones[slot], members)
            except CpsError as exc:
                messagebox.showerror("Open25 CPS", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.show_zone()

        ttk.Button(dlg, text="Add", command=save).grid(row=1, column=0, sticky="e", padx=8, pady=8)

    def remove_zone_channel(self):
        slot = self.current_zone()
        sel = self.zone_members.curselection()
        if slot is None or not sel:
            return
        members = zone_channels(self.zones[slot])
        del members[sel[0]]
        put_zone_channels(self.zones[slot], members)
        self.show_zone()

    def fill_contacts(self):
        self.ct_tree.delete(*self.ct_tree.get_children())
        for number in sorted(self.contacts):
            raw = self.contacts[number]
            if raw[0] in (0, 0xFF) or raw[0x14] == 0xFF:
                continue
            kind = {0: "Group", 1: "Private", 2: "All call"}.get(raw[0x14], str(raw[0x14]))
            self.ct_tree.insert("", "end", iid=str(number), values=(
                number, name_of(raw), decode_id(raw[0x10:0x14]), kind))

    def selected_contact(self):
        sel = self.ct_tree.selection()
        return int(sel[0]) if sel else None

    def edit_contact(self):
        number = self.selected_contact()
        if number is None:
            return
        self._contact_dialog(number, self.contacts[number])

    def add_contact(self):
        if not self.loaded:
            messagebox.showerror("Open25 CPS", "Read the radio or open a codeplug first.")
            return
        for number in range(1, CONTACTS + 1):
            raw = self.contacts.get(number)
            if raw is None or raw[0] in (0, 0xFF) or raw[0x14] == 0xFF:
                fresh = blank_contact()
                fresh[0x14] = 0
                fresh[0x17] = 0xFF
                put_name(fresh, f"Contact {number}")
                fresh[0x10:0x14] = encode_id(0)
                self.contacts[number] = fresh
                self.contacts_orig.setdefault(number, b"")
                self.fill_contacts()
                self.ct_tree.selection_set(str(number))
                self._contact_dialog(number, fresh)
                return
        messagebox.showerror("Open25 CPS", "All 1024 contacts are in use.")

    def delete_contact(self):
        number = self.selected_contact()
        if number is None:
            return
        self.contacts[number] = blank_contact()
        self.fill_contacts()

    def _contact_dialog(self, number, raw):
        dlg = tk.Toplevel(self)
        dlg.title(f"Contact {number}")
        dlg.transient(self)
        dlg.grab_set()
        name = tk.StringVar(value=name_of(raw))
        ident = tk.StringVar(value=str(decode_id(raw[0x10:0x14])))
        kind = tk.StringVar(value={0: "Group", 1: "Private", 2: "All call"}.get(raw[0x14], "Group"))
        ttk.Label(dlg, text="Name").grid(row=0, column=0, sticky="w", padx=8, pady=4)
        ttk.Entry(dlg, textvariable=name, width=24).grid(row=0, column=1, padx=8, pady=4)
        ttk.Label(dlg, text="ID").grid(row=1, column=0, sticky="w", padx=8, pady=4)
        ttk.Entry(dlg, textvariable=ident, width=24).grid(row=1, column=1, padx=8, pady=4)
        ttk.Label(dlg, text="Type").grid(row=2, column=0, sticky="w", padx=8, pady=4)
        ttk.Combobox(dlg, textvariable=kind, values=("Group", "Private", "All call"),
                     state="readonly", width=21).grid(row=2, column=1, padx=8, pady=4)

        def save():
            try:
                if not ident.get().strip().isdigit():
                    raise CpsError("ID must be a number")
                put_name(raw, name.get().strip())
                raw[0x10:0x14] = encode_id(int(ident.get().strip()))
                raw[0x14] = {"Group": 0, "Private": 1, "All call": 2}[kind.get()]
            except CpsError as exc:
                messagebox.showerror("Open25 CPS", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.fill_contacts()
            if raw[0] not in (0, 0xFF):
                self.ct_tree.selection_set(str(number))

        ttk.Button(dlg, text="OK", command=save).grid(row=3, column=1, sticky="e", padx=8, pady=8)


def self_test():
    assert decode_freq(encode_freq(438_500_000)) == 438_500_000
    assert encode_freq(438_500_000) == bytes.fromhex("00008543")
    assert decode_id(encode_id(9992345)) == 9992345
    assert encode_id(9992345) == bytes.fromhex("09992345")
    raw = blank_channel()
    apply_channel_form(raw, {
        "name": "Fire", "rx": "154.280", "tx": "154.280", "mode": "FM", "power": 0,
        "cc": "1", "slot": "1", "contact": "0", "wide": False, "rxonly": False,
    })
    assert name_of(raw) == "Fire"
    assert decode_freq(raw[0x10:0x14]) == 154_280_000
    assert tone_text(encode_tone("67.0")) == "67.0"
    assert encode_tone("67.0") == bytes.fromhex("7006")
    assert tone_text(encode_tone("D023")) == "D023"
    assert encode_tone("D023") == bytes.fromhex("2380")
    assert tone_text(encode_tone("D023I")) == "D023I"
    assert encode_tone("") == b"\xff\xff"
    apply_channel_form(raw, {
        "name": "Fire", "rx": "154.280", "tx": "154.280", "mode": "FM", "power": 0,
        "cc": "1", "slot": "1", "contact": "0", "wide": False, "rxonly": False,
        "rx_tone": "100.0", "tx_tone": "D023", "tot": "180",
    })
    assert tone_text(raw[0x20:0x22]) == "100.0"
    assert tone_text(raw[0x22:0x24]) == "D023"
    assert raw[0x1B] == 12
    assert p25_encode(0x293, 0x293, False) == b"\x00" * 5
    sector = bytearray(b"\xff" * KV_SIZE)
    ch = blank_channel()
    put_name(ch, "County")
    ch[0x18] = 1
    ch[0x33] |= 0x04
    sector = kv_apply(sector, 1, b"\x2a")
    sector = commit_mode_tag(sector, 1, ch, "P25", False, (0x123, 0x123, False), (True, 0, 1, False))
    kept = tag_parse(tags_in(sector)[1])
    assert air_name(kept, ch) == "P25"
    assert p25_decode(kept["params"])[:2] == (0x123, 0x123)
    assert kept["flags"] & TAG_TX
    state, _hdr, data = kv_info(sector)
    assert state == "valid" and any(k == 1 for k, _v in kv_walk(data))
    sector = commit_mode_tag(sector, 1, ch, "NXDN", True, (0x293, 0x293, False), (False, 12, 12, True))
    kept = tag_parse(tags_in(sector)[1])
    assert air_name(kept, ch) == "NXDN"
    rate, ran, _tx, sel = nxdn_decode(kept["params"])
    assert rate is False and ran == 12 and sel and not (kept["flags"] & TAG_TX)
    sector = commit_mode_tag(sector, 1, ch, "FM", False, (0x293, 0x293, False), (True, 0, 1, False))
    assert 1 not in tags_in(sector)
    assert channel_addr(1) == 0x3790
    assert channel_addr(129) == 0x20000 + 0x7B1C0
    assert contact_addr(1) == 0xA7620
    zone = blank_zone()
    put_zone_channels(zone, [1, 12])
    assert zone_channels(zone) == [1, 12]
    block = bytearray(0x10 + 48)
    block[0:2] = (1).to_bytes(2, "little")
    rec = memoryview(block)[0x10:0x10 + 48]
    put_name(rec, "Dispatch")
    rec[0x10:0x14] = encode_freq(154_280_000)
    rec[0x14:0x18] = encode_freq(154_280_000)
    rec[0x18] = 0x04  # high power, analog
    rec[0x19] = 0x80  # 25 kHz
    rec[0x1D] = 0x01
    rec[0x21:0x25] = b"\xff\xff\xff\xff"
    brought = convert_stock({0x12: bytes(block)}, bytearray(40))
    assert brought and 1 in brought["channels"]
    assert name_of(brought["channels"][1]) == "Dispatch"
    assert brought["channels"][1][0x19] == 9
    assert brought["channels"][1][0x33] & 0x02
    page = {"on": True, "audio": 0, "slots": [{"kind": 1, "a": 732, "b": 1985}] +
            [{"kind": 0, "a": 0, "b": 0} for _ in range(PAGE_SLOTS - 1)]}
    bits = [bytearray(16) for _ in range(BANKS)]
    bit_set(bits[0], 0, True)
    doc = json.loads(json.dumps(pack_codeplug(
        bytearray(40), bits, {1: raw}, bytearray(32), {}, {}, page)))
    back = unpack_codeplug(doc)
    assert bytes(back[2][1]) == bytes(raw)
    assert back[6]["on"] and back[6]["slots"][0]["a"] == 732 and back[6]["slots"][0]["b"] == 1985
    app = App()
    app.withdraw()
    app.update_idletasks()
    assert app.book.tabs()
    app.destroy()
    print("ok")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        App().mainloop()
