// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Open25-DM32 Contributors
// Two-tone and long-tone receive alert. The radio listens on the FM channel it is already on and plays a
// local alert when a selected pair, or one tone held, is heard. The tones are frequencies in Hz, typed on the
// radio. It does not transmit paging tones.
#ifndef RADIO_QCII_H
#define RADIO_QCII_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#define QCII_SLOTS	8
#define QCII_OFF	0
#define QCII_TWO	1
#define QCII_LONG	2
#define QCII_HZ_MIN	250
#define QCII_HZ_MAX	3500
#define QCII_AUDIO_ALWAYS	0	// hear the channel, and alert when a tone matches
#define QCII_AUDIO_CALL		1	// stay quiet until a tone matches, then play the voice

// Minimum tone durations in tenths of a second (0 = default). Rounded to 128 ms decode blocks.
#define QCII_A_DS_MIN		3u	// 0.3 s
#define QCII_A_DS_MAX		30u	// 3.0 s
#define QCII_A_DS_DEF		8u	// 0.8 s (6 blocks = 768 ms for a 1.0 s first tone)
#define QCII_B_DS_MIN		5u	// 0.5 s
#define QCII_B_DS_MAX		50u	// 5.0 s
#define QCII_B_DS_DEF		15u	// 1.5 s (12 blocks = 1536 ms for a 3.0 s second tone)
#define QCII_LONG_DS_MIN	20u	// 2.0 s
#define QCII_LONG_DS_MAX	100u	// 10.0 s
#define QCII_LONG_DS_DEF	60u	// 6.0 s (47 blocks = 6016 ms for an 8.0 s long tone)

typedef struct {
	uint8_t kind;		// QCII_OFF, QCII_TWO or QCII_LONG
	uint8_t pad;
	uint16_t a_hz;		// first tone, Hz. 0 = not set. The same tone twice is a long tone
	uint16_t b_hz;		// second tone; ignored for a long tone
} qcii_slot_t;

typedef struct {
	uint8_t a_ds;		// minimum Tone A duration in tenths of a second (0 = default)
	uint8_t b_ds;		// minimum Tone B duration in tenths of a second (0 = default)
	uint8_t long_ds;	// minimum Long tone duration in tenths of a second (0 = default)
} qcii_times_t;

typedef struct {
	uint8_t kind;
	uint16_t a_hz, b_hz;
} qcii_alert_t;

void qcii_hz_text(uint16_t hz, char *buf, size_t n);	// "732", or empty when unset or out of range

// Decoder. qcii_feed returns the lowest slot that matched on this call, or -1. Sample rate is 8 kHz.
void qcii_set_slots(bool on, const qcii_slot_t *slots, uint8_t n);
void qcii_set_times(const qcii_times_t *times);
void qcii_get_times(qcii_times_t *out);
void qcii_reset(void);
int qcii_feed(const int16_t *pcm, unsigned n, uint32_t now_ms);
bool qcii_active(void);
bool qcii_calls_only(void);		// the stored radio-wide choice; channels decide for themselves
void qcii_note_time(uint32_t now_ms);
bool qcii_quiet(bool selective);	// this channel is selective, tones are armed, and the voice hold is over
// A selected tone has started and the pair or long tone has not finished or failed. Scan stays on the channel.
bool qcii_busy(void);
bool qcii_hold_open(uint32_t now_ms);	// about 45 s after a match, so the voice that follows is heard
// While a carrier is already up: one 128 ms tone block, the first 32 ms audio half, and a poll.
// A quiet channel does not use this. The scan keeps its normal stop and a page still pauses once a tone starts.
#define QCII_SCAN_DWELL_MS	200
bool qcii_alert_get(qcii_alert_t *out, uint32_t now_ms);

// The screen edits this copy. The radio task applies it and writes it back to settings.
void qcii_program_load(uint8_t on, uint8_t audio, const qcii_slot_t *slots);
void qcii_program_load_times(const qcii_times_t *times);
void qcii_program_get(uint8_t *on, uint8_t *audio, qcii_slot_t *slots);
void qcii_program_get_times(qcii_times_t *out);
void qcii_program_set(uint8_t on, uint8_t audio, const qcii_slot_t *slots);
void qcii_program_set_times(const qcii_times_t *times);
bool qcii_program_dirty(void);
uint8_t qcii_program_capture(uint8_t *on, uint8_t *audio, qcii_slot_t *slots);
uint8_t qcii_program_capture_all(uint8_t *on, uint8_t *audio, qcii_slot_t *slots, qcii_times_t *times);
void qcii_program_apply(void);
void qcii_program_stored(uint8_t seq);

// The FM sample source. Unbound, start fails and read returns nothing, so host tests never need the modem.
// Start while already started begins again from the newest sample (the radio retuned).
void qcii_audio_bind(bool (*start)(void), void (*stop)(void), uint16_t (*read)(int16_t *, uint16_t));
bool qcii_audio_start(void);
void qcii_audio_stop(void);
uint16_t qcii_audio_read(int16_t *buf, uint16_t max);

#endif
