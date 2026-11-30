// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Open25-DM32 Contributors
// Motorola Quick Call II receive alert. The radio listens on the FM channel it is already on and plays a
// local alert when a selected two-tone pair or long tone is heard. It does not transmit paging tones.
#ifndef RADIO_QCII_H
#define RADIO_QCII_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#define QCII_SLOTS	8
#define QCII_OFF	0
#define QCII_TWO	1
#define QCII_LONG	2
#define QCII_TONES	80
#define QCII_GROUPS	8

typedef struct {
	uint8_t kind;		// QCII_OFF, QCII_TWO or QCII_LONG
	uint8_t a;		// tone index 0..79 (group slot * 10 + key)
	uint8_t b;		// second tone; ignored for a long tone. The same tone twice is a long tone
} qcii_slot_t;

typedef struct {
	uint8_t kind;
	uint8_t a, b;
} qcii_alert_t;

// The 80 Quick Call II tones in group order (groups 1, 2, 3, 4, 5, 6, 10, 11), key 0..9 inside each group.
// Group 3 follows Motorola's key order. Returns 0xFF when the group slot or key is out of range.
uint8_t qcii_tone(uint8_t group, uint8_t key);
const uint8_t *qcii_group_ids(void);	// eight group numbers
void qcii_freq_text(uint8_t index, char *buf, size_t n);	// "330.5"

// Decoder. qcii_feed returns the lowest slot that matched on this call, or -1. Sample rate is 8 kHz.
void qcii_set_slots(bool on, const qcii_slot_t *slots, uint8_t n);
void qcii_reset(void);
int qcii_feed(const int16_t *pcm, unsigned n, uint32_t now_ms);
bool qcii_active(void);
// A selected tone has started and the pair or long tone has not finished or failed. Scan stays on the channel.
bool qcii_busy(void);
bool qcii_hold_open(uint32_t now_ms);	// about 45 s after a match, so the voice that follows is heard
// An FM scan stop must last at least this long, or the radio steps off before one tone block (128 ms) is in.
#define QCII_SCAN_DWELL_MS	400
bool qcii_alert_get(qcii_alert_t *out, uint32_t now_ms);

// The screen edits this copy. The radio task applies it and writes it back to settings.
void qcii_program_load(uint8_t on, const qcii_slot_t *slots);
void qcii_program_get(uint8_t *on, qcii_slot_t *slots);
void qcii_program_set(uint8_t on, const qcii_slot_t *slots);
bool qcii_program_dirty(void);
uint8_t qcii_program_capture(uint8_t *on, qcii_slot_t *slots);
void qcii_program_apply(void);
void qcii_program_stored(uint8_t seq);

// The FM sample source. Unbound, start fails and read returns nothing, so host tests never need the modem.
void qcii_audio_bind(bool (*start)(void), void (*stop)(void), uint16_t (*read)(int16_t *, uint16_t));
bool qcii_audio_start(void);
void qcii_audio_stop(void);
uint16_t qcii_audio_read(int16_t *buf, uint16_t max);

#endif
