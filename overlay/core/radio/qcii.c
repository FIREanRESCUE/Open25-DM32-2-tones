// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Open25-DM32 Contributors
// Motorola Quick Call II receiver (qcii.h). Receive only: this never generates a page.
#include "radio/qcii.h"
#include <stdio.h>
#include <string.h>

#define QCII_FS			8000
#define QCII_N			1024
#define QCII_A_BLOCKS		6	/* 768 ms of the 1.0 s first tone */
#define QCII_GAP_BLOCKS		2	/* at most 256 ms between the tones; Quick Call II has none */
#define QCII_B_BLOCKS		12	/* 1536 ms of the 3.0 s second tone, so the alert is during it */
#define QCII_LONG_BLOCKS	48	/* 6144 ms of the 8.0 s long tone */
#define QCII_REARM_BLOCKS	8	/* about 1 s of something else, then another page can match */
#define QCII_HOLD_MS		45000u
#define QCII_ALERT_MS		20000u
/* A pure tone, or one about 1% off, lands near 1.0 (power*2 / (energy*N)). A neighbor 8 Hz
 * away stays under 0.25 and two tones at once near 0.5, so 0.70 keeps the tone. When two armed
 * tones are both close, the louder one has to lead by about a tenth or the block is neither. */
#define QCII_RATIO_NUM		70
#define QCII_RATIO_DEN		100
#define QCII_LEAD_NUM		11
#define QCII_LEAD_DEN		10
#define QCII_ENERGY_FLOOR	(1600 * QCII_N)	/* RMS about 40 after the sample shift, else silence */

enum { ST_IDLE, ST_A, ST_GAP, ST_B, ST_LONG, ST_HOLD };

/* Decihertz, group then key. Group 3 is Motorola's key order, not low to high. */
static const uint16_t qcii_dhz[QCII_TONES] = {
	3305, 3490, 3685, 3890, 4108, 4337, 4579, 4835, 5105, 5390,
	5691, 6009, 6345, 6699, 7073, 7468, 7885, 8325, 8790, 9281,
	10924, 2885, 2965, 3047, 3138, 9537, 9799, 10069, 10347, 10632,
	3217, 3396, 3586, 3786, 3998, 4221, 4457, 4705, 4968, 5246,
	5539, 5848, 6174, 6519, 6883, 7268, 7674, 8102, 8555, 9032,
	11225, 11534, 11852, 12178, 12514, 12858, 13212, 13576, 13950, 14334,
	14729, 15135, 15552, 15980, 16420, 16872, 17337, 17815, 18305, 18810,
	19302, 19890, 20438, 20945, 21556, 22122, 22717, 23346, 24010, 24682,
};

/* Q14 of 2*cos(2*pi*f/fs) at 0.99*f, f and 1.01*f. Three resonators cover a tone about 1% off. */
static const int16_t qcii_coeff[QCII_TONES][3] = {
	{ 31692, 31670, 31648 },
	{ 31569, 31545, 31520 },
	{ 31432, 31405, 31378 },
	{ 31281, 31251, 31220 },
	{ 31111, 31077, 31044 },
	{ 30922, 30885, 30848 },
	{ 30713, 30672, 30630 },
	{ 30480, 30434, 30387 },
	{ 30220, 30169, 30118 },
	{ 29932, 29875, 29818 },
	{ 29612, 29549, 29485 },
	{ 29256, 29186, 29115 },
	{ 28860, 28783, 28704 },
	{ 28422, 28336, 28249 },
	{ 27936, 27841, 27744 },
	{ 27397, 27291, 27184 },
	{ 26800, 26683, 26564 },
	{ 26139, 26010, 25879 },
	{ 25408, 25265, 25120 },
	{ 24600, 24441, 24282 },
	{ 21641, 21429, 21216 },
	{ 31947, 31930, 31914 },
	{ 31901, 31884, 31866 },
	{ 31853, 31834, 31815 },
	{ 31797, 31778, 31758 },
	{ 24164, 23998, 23830 },
	{ 23708, 23533, 23357 },
	{ 23228, 23045, 22860 },
	{ 22723, 22530, 22336 },
	{ 22194, 21992, 21789 },
	{ 31748, 31728, 31707 },
	{ 31632, 31609, 31586 },
	{ 31502, 31477, 31451 },
	{ 31358, 31330, 31301 },
	{ 31197, 31166, 31134 },
	{ 31019, 30984, 30948 },
	{ 30820, 30781, 30741 },
	{ 30600, 30556, 30512 },
	{ 30354, 30305, 30256 },
	{ 30080, 30026, 29971 },
	{ 29776, 29716, 29656 },
	{ 29438, 29372, 29305 },
	{ 29064, 28990, 28916 },
	{ 28648, 28566, 28483 },
	{ 28186, 28095, 28004 },
	{ 27673, 27573, 27471 },
	{ 27106, 26994, 26882 },
	{ 26478, 26355, 26230 },
	{ 25782, 25645, 25508 },
	{ 25014, 24863, 24711 },
	{ 21060, 20837, 20614 },
	{ 20450, 20218, 19983 },
	{ 19811, 19567, 19322 },
	{ 19143, 18888, 18631 },
	{ 18442, 18175, 17906 },
	{ 17711, 17432, 17151 },
	{ 16946, 16654, 16360 },
	{ 16145, 15840, 15533 },
	{ 15309, 14991, 14671 },
	{ 14438, 14105, 13772 },
	{ 13527, 13181, 12833 },
	{ 12579, 12218, 11856 },
	{ 11591, 11216, 10839 },
	{ 10565, 10175, 9783 },
	{ 9498, 9093, 8686 },
	{ 8390, 7969, 7548 },
	{ 7239, 6804, 6367 },
	{ 6047, 5596, 5143 },
	{ 4816, 4349, 3882 },
	{ 3540, 3058, 2576 },
	{ 2291, 1795, 1299 },
	{ 795, 283, -229 },
	{ -601, -1127, -1653 },
	{ -1892, -2430, -2967 },
	{ -3443, -3995, -4545 },
	{ -4874, -5436, -5997 },
	{ -6367, -6940, -7510 },
	{ -7931, -8512, -9091 },
	{ -9561, -10150, -10736 },
	{ -11185, -11780, -12370 },
};

static const uint8_t qcii_groups[QCII_GROUPS] = { 1, 2, 3, 4, 5, 6, 10, 11 };

typedef struct {
	uint8_t kind;
	uint8_t a, b;
	uint8_t state, run, miss;
} slot_rt_t;

static slot_rt_t rt[QCII_SLOTS];
static uint8_t monitor_on;
static uint8_t det_n;
static uint8_t det_tone[QCII_SLOTS * 2];
static int16_t acc[QCII_N];
static unsigned acc_n;
static uint32_t hold_ms;
static volatile uint32_t alert_seq;
static volatile uint8_t alert_kind, alert_a, alert_b;
static volatile uint32_t alert_ms;

static qcii_slot_t edit_slots[QCII_SLOTS];
static uint8_t edit_on;
static volatile uint8_t edit_seq;
static volatile uint8_t edit_dirty;
static volatile uint8_t edit_pending;

static bool (*audio_start)(void);
static void (*audio_stop)(void);
static uint16_t (*audio_read)(int16_t *, uint16_t);

static uint8_t effective_kind(const qcii_slot_t *s)
{
	if (s->kind != QCII_TWO && s->kind != QCII_LONG)
		return QCII_OFF;
	if (s->a >= QCII_TONES)
		return QCII_OFF;
	if (s->kind == QCII_TWO && (s->b >= QCII_TONES || s->a == s->b))
		return s->a == s->b && s->b < QCII_TONES ? QCII_LONG : QCII_OFF;
	return s->kind;
}

static void clear_decode(void)
{
	uint8_t i;
	for (i = 0; i < QCII_SLOTS; i++) {
		rt[i].state = ST_IDLE;
		rt[i].run = 0;
		rt[i].miss = 0;
	}
	acc_n = 0;
}

void qcii_reset(void)
{
	clear_decode();
	hold_ms = 0;
}

uint8_t qcii_tone(uint8_t group, uint8_t key)
{
	if (group >= QCII_GROUPS || key >= 10)
		return 0xFFu;
	return (uint8_t)(group * 10u + key);
}

const uint8_t *qcii_group_ids(void)
{
	return qcii_groups;
}

void qcii_freq_text(uint8_t index, char *buf, size_t n)
{
	unsigned d;
	if (buf == NULL || n == 0)
		return;
	if (index >= QCII_TONES) {
		buf[0] = 0;
		return;
	}
	d = qcii_dhz[index];
	snprintf(buf, n, "%u.%u", d / 10u, d % 10u);
}

static void configure(bool on, const qcii_slot_t *slots, uint8_t n)
{
	qcii_slot_t tmp[QCII_SLOTS];
	uint8_t i, k;

	memset(tmp, 0, sizeof tmp);
	if (slots != NULL) {
		if (n > QCII_SLOTS)
			n = QCII_SLOTS;
		memcpy(tmp, slots, (size_t)n * sizeof tmp[0]);
	}
	monitor_on = on ? 1u : 0u;
	det_n = 0;
	for (i = 0; i < QCII_SLOTS; i++) {
		uint8_t kind = monitor_on ? effective_kind(&tmp[i]) : QCII_OFF;
		rt[i].kind = kind;
		rt[i].a = tmp[i].a;
		rt[i].b = tmp[i].b;
		rt[i].state = ST_IDLE;
		rt[i].run = rt[i].miss = 0;
		if (kind == QCII_OFF)
			continue;
		for (k = 0; k < det_n; k++) {
			if (det_tone[k] == tmp[i].a)
				break;
		}
		if (k == det_n && det_n < (uint8_t)sizeof det_tone)
			det_tone[det_n++] = tmp[i].a;
		if (kind == QCII_TWO) {
			for (k = 0; k < det_n; k++) {
				if (det_tone[k] == tmp[i].b)
					break;
			}
			if (k == det_n && det_n < (uint8_t)sizeof det_tone)
				det_tone[det_n++] = tmp[i].b;
		}
	}
	acc_n = 0;
}

void qcii_set_slots(bool on, const qcii_slot_t *slots, uint8_t n)
{
	configure(on, slots, n);
}

bool qcii_active(void)
{
	uint8_t i;
	if (!monitor_on)
		return false;
	for (i = 0; i < QCII_SLOTS; i++) {
		if (rt[i].kind != QCII_OFF)
			return true;
	}
	return false;
}

bool qcii_busy(void)
{
	uint8_t i;
	if (!monitor_on)
		return false;
	for (i = 0; i < QCII_SLOTS; i++) {
		uint8_t st = rt[i].state;
		if (st == ST_A || st == ST_GAP || st == ST_B || st == ST_LONG)
			return true;
	}
	return false;
}

static void publish(uint8_t kind, uint8_t a, uint8_t b, uint32_t now)
{
	alert_seq++;
	alert_kind = kind;
	alert_a = a;
	alert_b = b;
	alert_ms = now == 0 ? 1u : now;
	hold_ms = alert_ms;
	alert_seq++;
}

bool qcii_hold_open(uint32_t now_ms)
{
	uint32_t t = hold_ms;
	return t != 0 && (uint32_t)(now_ms - t) < QCII_HOLD_MS;
}

bool qcii_alert_get(qcii_alert_t *out, uint32_t now_ms)
{
	uint32_t s1, s2, ms;
	uint8_t kind, a, b;

	if (out == NULL)
		return false;
	do {
		s1 = alert_seq;
		if (s1 & 1u)
			continue;
		kind = alert_kind;
		a = alert_a;
		b = alert_b;
		ms = alert_ms;
		s2 = alert_seq;
	} while (s1 != s2);
	if (s1 == 0 || ms == 0 || (uint32_t)(now_ms - ms) >= QCII_ALERT_MS)
		return false;
	out->kind = kind;
	out->a = a;
	out->b = b;
	return true;
}

static int64_t goertzel(const int16_t *x, int32_t coeff)
{
	int64_t s1 = 0, s2 = 0;
	unsigned i;

	for (i = 0; i < QCII_N; i++) {
		int64_t s0 = (int64_t)(x[i] >> 4) + (coeff * s1) / 16384 - s2;
		s2 = s1;
		s1 = s0;
	}
	{
		int64_t power = s1 * s1 + s2 * s2 - ((coeff * s1) / 16384) * s2;
		return power > 0 ? power : 0;
	}
}

static int64_t tone_power(const int16_t *x, uint8_t index)
{
	int64_t best = 0;
	unsigned k;
	for (k = 0; k < 3; k++) {
		int64_t p = goertzel(x, qcii_coeff[index][k]);
		if (p > best)
			best = p;
	}
	return best;
}

static int slot_step(slot_rt_t *s, int heard)
{
	bool is_a = heard == (int)s->a;
	bool is_b = s->kind == QCII_TWO && heard == (int)s->b;

	switch (s->state) {
	case ST_IDLE:
		if (!is_a)
			return 0;
		s->state = s->kind == QCII_LONG ? ST_LONG : ST_A;
		s->run = 1;
		s->miss = 0;
		return 0;
	case ST_A:
		if (is_a) {
			if (s->run < 255)
				s->run++;
			return 0;
		}
		if (s->run < QCII_A_BLOCKS) {
			s->state = ST_IDLE;
			return 0;
		}
		if (is_b) {
			s->state = ST_B;
			s->run = 1;
			s->miss = 0;
			return 0;
		}
		if (heard < 0) {
			s->state = ST_GAP;
			s->miss = 1;
			return 0;
		}
		s->state = ST_IDLE;
		return 0;
	case ST_GAP:
		if (is_b) {
			s->state = ST_B;
			s->run = 1;
			return 0;
		}
		if (is_a)
			return 0;
		if (heard < 0) {
			if (++s->miss > QCII_GAP_BLOCKS)
				s->state = ST_IDLE;
			return 0;
		}
		s->state = ST_IDLE;
		return 0;
	case ST_B:
		if (!is_b) {
			s->state = ST_IDLE;
			return 0;
		}
		if (++s->run >= QCII_B_BLOCKS) {
			s->state = ST_HOLD;
			s->miss = 0;
			return 1;
		}
		return 0;
	case ST_LONG:
		if (!is_a) {
			s->state = ST_IDLE;
			return 0;
		}
		if (++s->run >= QCII_LONG_BLOCKS) {
			s->state = ST_HOLD;
			s->miss = 0;
			return 1;
		}
		return 0;
	case ST_HOLD:
		if ((s->kind == QCII_LONG && is_a) || (s->kind == QCII_TWO && (is_a || is_b))) {
			s->miss = 0;
			return 0;
		}
		if (++s->miss >= QCII_REARM_BLOCKS)
			s->state = ST_IDLE;
		return 0;
	default:
		s->state = ST_IDLE;
		return 0;
	}
}

static int decode_block(const int16_t *x, uint32_t now)
{
	int64_t energy = 0, best_p = 0, second_p = 0;
	int best = -1;
	int heard = -1;
	unsigned i;
	int matched = -1;

	if (!monitor_on || det_n == 0)
		return -1;
	for (i = 0; i < QCII_N; i++) {
		int32_t v = x[i] >> 4;
		energy += (int64_t)v * v;
	}
	for (i = 0; i < det_n; i++) {
		int64_t p = tone_power(x, det_tone[i]);
		if (p > best_p) {
			second_p = best_p;
			best_p = p;
			best = (int)i;
		} else if (p > second_p) {
			second_p = p;
		}
	}
	if (best >= 0 && energy >= QCII_ENERGY_FLOOR &&
	    best_p * QCII_RATIO_DEN > energy * (int64_t)QCII_N * QCII_RATIO_NUM / 2 &&
	    (second_p == 0 || best_p * QCII_LEAD_DEN >= second_p * QCII_LEAD_NUM))
		heard = det_tone[best];
	for (i = 0; i < QCII_SLOTS; i++) {
		if (rt[i].kind == QCII_OFF)
			continue;
		if (slot_step(&rt[i], heard) && matched < 0) {
			matched = (int)i;
			publish(rt[i].kind, rt[i].a, rt[i].b, now);
		}
	}
	return matched;
}

int qcii_feed(const int16_t *pcm, unsigned n, uint32_t now_ms)
{
	int matched = -1;

	if (pcm == NULL || n == 0 || !monitor_on)
		return -1;
	while (n > 0) {
		unsigned take = QCII_N - acc_n;
		int got;
		if (take > n)
			take = n;
		memcpy(acc + acc_n, pcm, take * sizeof acc[0]);
		acc_n += take;
		pcm += take;
		n -= take;
		if (acc_n < QCII_N)
			break;
		got = decode_block(acc, now_ms);
		acc_n = 0;
		if (got >= 0 && matched < 0)
			matched = got;
	}
	return matched;
}

static uint8_t copy_edit(uint8_t *on, qcii_slot_t *slots)
{
	uint8_t s1, s2;
	do {
		s1 = edit_seq;
		if (s1 & 1u)
			continue;
		if (on != NULL)
			*on = edit_on;
		if (slots != NULL)
			memcpy(slots, edit_slots, sizeof edit_slots);
		s2 = edit_seq;
	} while (s1 != s2);
	return s1;
}

void qcii_program_load(uint8_t on, const qcii_slot_t *slots)
{
	qcii_slot_t tmp[QCII_SLOTS];
	uint8_t i;

	if (edit_seq != 0)
		return;
	memset(tmp, 0, sizeof tmp);
	if (slots != NULL) {
		memcpy(tmp, slots, sizeof tmp);
		for (i = 0; i < QCII_SLOTS; i++) {
			if (tmp[i].kind > QCII_LONG)
				tmp[i].kind = QCII_OFF;
			if (tmp[i].a >= QCII_TONES)
				tmp[i].a = 0;
			if (tmp[i].b >= QCII_TONES)
				tmp[i].b = 0;
		}
	}
	edit_on = on ? 1u : 0u;
	memcpy(edit_slots, tmp, sizeof edit_slots);
	configure(edit_on != 0, edit_slots, QCII_SLOTS);
}

void qcii_program_get(uint8_t *on, qcii_slot_t *slots)
{
	(void)copy_edit(on, slots);
}

void qcii_program_set(uint8_t on, const qcii_slot_t *slots)
{
	qcii_slot_t tmp[QCII_SLOTS];
	uint8_t i;

	memset(tmp, 0, sizeof tmp);
	if (slots != NULL)
		memcpy(tmp, slots, sizeof tmp);
	for (i = 0; i < QCII_SLOTS; i++) {
		if (tmp[i].kind > QCII_LONG)
			tmp[i].kind = QCII_OFF;
		if (tmp[i].a >= QCII_TONES)
			tmp[i].a = 0;
		if (tmp[i].b >= QCII_TONES)
			tmp[i].b = 0;
	}
	edit_seq++;
	edit_on = on ? 1u : 0u;
	memcpy(edit_slots, tmp, sizeof edit_slots);
	edit_dirty = 1;
	edit_pending = 1;
	edit_seq++;
}

bool qcii_program_dirty(void)
{
	return edit_dirty != 0;
}

uint8_t qcii_program_capture(uint8_t *on, qcii_slot_t *slots)
{
	return copy_edit(on, slots);
}

void qcii_program_apply(void)
{
	uint8_t on, seq;
	qcii_slot_t slots[QCII_SLOTS];

	if (!edit_pending)
		return;
	seq = copy_edit(&on, slots);
	configure(on != 0, slots, QCII_SLOTS);
	if (edit_seq == seq)
		edit_pending = 0;
}

void qcii_program_stored(uint8_t seq)
{
	if (edit_seq == seq)
		edit_dirty = 0;
}

void qcii_audio_bind(bool (*start)(void), void (*stop)(void), uint16_t (*read)(int16_t *, uint16_t))
{
	audio_start = start;
	audio_stop = stop;
	audio_read = read;
}

bool qcii_audio_start(void)
{
	return audio_start != NULL && audio_start();
}

void qcii_audio_stop(void)
{
	if (audio_stop != NULL)
		audio_stop();
}

uint16_t qcii_audio_read(int16_t *buf, uint16_t max)
{
	if (audio_read == NULL || buf == NULL)
		return 0;
	return audio_read(buf, max);
}
