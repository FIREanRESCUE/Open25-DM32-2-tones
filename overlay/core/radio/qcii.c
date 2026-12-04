// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Open25-DM32 Contributors
// Two-tone and long-tone receiver (qcii.h). Receive only: this never generates a page.
#include "radio/qcii.h"
#include <stdio.h>
#include <string.h>

#define QCII_FS			8000
#define QCII_N			1024
#define QCII_A_BLOCKS		6	/* default 0.8 s (768 ms) of the 1.0 s first tone */
#define QCII_GAP_BLOCKS		2	/* at most 256 ms between the tones; Quick Call II has none */
#define QCII_B_BLOCKS		12	/* default 1.5 s (1536 ms) of the 3.0 s second tone */
#define QCII_LONG_BLOCKS	47	/* default 6.0 s (6016 ms) of the 8.0 s long tone */
#define QCII_REARM_BLOCKS	8	/* about 1 s of something else, then another page can match */
#define QCII_HOLD_MS		45000u
#define QCII_ALERT_MS		20000u
/* A tone within 1% of a code stays well above 0.60 (power*2 / (energy*N)) even with CTCSS bleed and
 * FM discriminator noise. A neighbor 8 Hz away stays under 0.25 and two equal tones at once near 0.50,
 * so 0.60 keeps real pages while still rejecting simultaneous tones and noise. When two armed tones are
 * both close, the louder one has to lead by about a tenth or the block is neither. */
#define QCII_RATIO_NUM		60
#define QCII_RATIO_DEN		100
#define QCII_LEAD_NUM		11
#define QCII_LEAD_DEN		10
#define QCII_ENERGY_FLOOR	(1600 * QCII_N)	/* RMS about 40 after the sample shift, else silence */
/* Resonators for one typed frequency, from 0.99*f to 1.01*f. A 1024-point resonator stays above
 * the threshold for about 2.5 Hz either side, so the runs stay under about 3 Hz apart. */
#define QCII_DET_MAX		(QCII_SLOTS * 2)
#define QCII_BINS_MAX		28

enum { ST_IDLE, ST_A, ST_GAP, ST_B, ST_LONG, ST_HOLD };

typedef struct {
	uint16_t hz;
	uint16_t c0, cn;
} det_t;

typedef struct {
	uint8_t kind;
	uint8_t state, run, miss;
	uint16_t a, b;
} slot_rt_t;

static slot_rt_t rt[QCII_SLOTS];
static uint8_t monitor_on;
static uint8_t audio_mode;
static uint32_t tick_ms;
static uint8_t a_blocks = QCII_A_BLOCKS;
static uint8_t b_blocks = QCII_B_BLOCKS;
static uint8_t long_blocks = QCII_LONG_BLOCKS;
static qcii_times_t run_times = { QCII_A_DS_DEF, QCII_B_DS_DEF, QCII_LONG_DS_DEF };
static uint8_t det_n;
static det_t det[QCII_DET_MAX];
static int16_t coeff_tab[QCII_DET_MAX * QCII_BINS_MAX];
static uint16_t coeff_n;
static int16_t acc[QCII_N];
static unsigned acc_n;
static uint32_t hold_ms;
static volatile uint32_t alert_seq;
static volatile uint8_t alert_kind;
static volatile uint16_t alert_a, alert_b;
static volatile uint32_t alert_ms;

static qcii_slot_t edit_slots[QCII_SLOTS];
static qcii_times_t edit_times = { QCII_A_DS_DEF, QCII_B_DS_DEF, QCII_LONG_DS_DEF };
static uint8_t edit_on;
static uint8_t edit_audio;
static volatile uint8_t edit_seq;
static volatile uint8_t edit_dirty;
static volatile uint8_t edit_pending;

static bool (*audio_start)(void);
static void (*audio_stop)(void);
static uint16_t (*audio_read)(int16_t *, uint16_t);

_Static_assert(sizeof(qcii_slot_t) == 6, "qcii slot size");

static bool hz_ok(uint16_t hz)
{
	return hz >= QCII_HZ_MIN && hz <= QCII_HZ_MAX;
}

/* round(32768 * cos(2*pi*mhz/1000/8000)), the Q14 Goertzel coefficient. Integer series, no libm.
 * Checked against that rounding from 250 Hz to 3500 Hz: the result is off by at most 1. */
static int16_t coeff_mhz(uint32_t mhz)
{
	int sign = 1;
	int64_t x, x2, t, c, q;

	if (mhz > 2000000u) {
		mhz = 4000000u - mhz;
		sign = -1;
	}
	x = (2LL * 52707179LL * (int64_t)mhz) / 8000000LL;
	x2 = (x * x) >> 24;
	t = (int64_t)1 << 24;
	c = t;
	t = (t * x2) >> 24; t /= 2;   c -= t;
	t = (t * x2) >> 24; t /= 12;  c += t;
	t = (t * x2) >> 24; t /= 30;  c -= t;
	t = (t * x2) >> 24; t /= 56;  c += t;
	t = (t * x2) >> 24; t /= 90;  c -= t;
	t = (t * x2) >> 24; t /= 132; c += t;
	t = (t * x2) >> 24; t /= 182; c -= t;
	q = sign < 0 ? -c : c;
	if (q >= 0)
		q = (q + 256) >> 9;
	else {
		int64_t n = -q;
		q = -((n + 256) >> 9);
	}
	if (q > 32767)
		q = 32767;
	if (q < -32768)
		q = -32768;
	return (int16_t)q;
}

static void add_det(uint16_t hz)
{
	uint32_t lo, hi, span, points, i;
	uint8_t k;

	if (!hz_ok(hz))
		return;
	for (k = 0; k < det_n; k++) {
		if (det[k].hz == hz)
			return;
	}
	if (det_n >= QCII_DET_MAX)
		return;
	lo = (uint32_t)hz * 990u;
	hi = (uint32_t)hz * 1010u;
	span = hi - lo;
	points = span / 3000u + 1u;
	if ((span % 3000u) != 0u)
		points++;
	if (points < 3u)
		points = 3u;
	if (points > QCII_BINS_MAX)
		points = QCII_BINS_MAX;
	if ((uint32_t)coeff_n + points > (uint32_t)(sizeof coeff_tab / sizeof coeff_tab[0]))
		return;
	det[det_n].hz = hz;
	det[det_n].c0 = coeff_n;
	for (i = 0; i < points; i++) {
		uint32_t mhz = lo + (uint32_t)(((uint64_t)span * i) / (points - 1u));
		coeff_tab[coeff_n++] = coeff_mhz(mhz);
	}
	det[det_n].cn = coeff_n;
	det_n++;
}

static uint8_t effective_kind(const qcii_slot_t *s)
{
	if (s->kind != QCII_TWO && s->kind != QCII_LONG)
		return QCII_OFF;
	if (!hz_ok(s->a_hz))
		return QCII_OFF;
	if (s->kind == QCII_TWO && (!hz_ok(s->b_hz) || s->a_hz == s->b_hz))
		return s->a_hz == s->b_hz ? QCII_LONG : QCII_OFF;
	return s->kind;
}

static void clamp_slot(qcii_slot_t *s)
{
	if (s->kind > QCII_LONG)
		s->kind = QCII_OFF;
	if (s->a_hz != 0 && !hz_ok(s->a_hz))
		s->a_hz = 0;
	if (s->b_hz != 0 && !hz_ok(s->b_hz))
		s->b_hz = 0;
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

void qcii_hz_text(uint16_t hz, char *buf, size_t n)
{
	if (buf == NULL || n == 0)
		return;
	if (!hz_ok(hz)) {
		buf[0] = 0;
		return;
	}
	snprintf(buf, n, "%u", (unsigned)hz);
}

static void configure(bool on, const qcii_slot_t *slots, uint8_t n)
{
	qcii_slot_t tmp[QCII_SLOTS];
	uint8_t i;

	memset(tmp, 0, sizeof tmp);
	if (slots != NULL) {
		if (n > QCII_SLOTS)
			n = QCII_SLOTS;
		memcpy(tmp, slots, (size_t)n * sizeof tmp[0]);
	}
	monitor_on = on ? 1u : 0u;
	det_n = 0;
	coeff_n = 0;
	for (i = 0; i < QCII_SLOTS; i++) {
		uint8_t kind = monitor_on ? effective_kind(&tmp[i]) : QCII_OFF;
		rt[i].kind = kind;
		rt[i].a = tmp[i].a_hz;
		rt[i].b = tmp[i].b_hz;
		rt[i].state = ST_IDLE;
		rt[i].run = rt[i].miss = 0;
		if (kind == QCII_OFF)
			continue;
		add_det(tmp[i].a_hz);
		if (kind == QCII_TWO)
			add_det(tmp[i].b_hz);
	}
	acc_n = 0;
}

static uint8_t clamp_ds(uint8_t v, uint8_t lo, uint8_t hi, uint8_t def)
{
	if (v == 0)
		return def;
	if (v < lo)
		return lo;
	if (v > hi)
		return hi;
	return v;
}

static qcii_times_t norm_times(const qcii_times_t *t)
{
	qcii_times_t r;
	if (t == NULL) {
		r.a_ds = QCII_A_DS_DEF;
		r.b_ds = QCII_B_DS_DEF;
		r.long_ds = QCII_LONG_DS_DEF;
		return r;
	}
	r.a_ds = clamp_ds(t->a_ds, QCII_A_DS_MIN, QCII_A_DS_MAX, QCII_A_DS_DEF);
	r.b_ds = clamp_ds(t->b_ds, QCII_B_DS_MIN, QCII_B_DS_MAX, QCII_B_DS_DEF);
	r.long_ds = clamp_ds(t->long_ds, QCII_LONG_DS_MIN, QCII_LONG_DS_MAX, QCII_LONG_DS_DEF);
	return r;
}

static uint8_t ds_to_blocks(uint8_t ds)
{
	uint32_t b = ((uint32_t)ds * 100u + 64u) / 128u;
	if (b < 2u)
		b = 2u;
	if (b > 250u)
		b = 250u;
	return (uint8_t)b;
}

static void apply_times(const qcii_times_t *times)
{
	run_times = norm_times(times);
	a_blocks = ds_to_blocks(run_times.a_ds);
	b_blocks = ds_to_blocks(run_times.b_ds);
	long_blocks = ds_to_blocks(run_times.long_ds);
}

void qcii_set_slots(bool on, const qcii_slot_t *slots, uint8_t n)
{
	configure(on, slots, n);
}

void qcii_set_times(const qcii_times_t *times)
{
	apply_times(times);
}

void qcii_get_times(qcii_times_t *out)
{
	if (out != NULL)
		*out = run_times;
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

bool qcii_calls_only(void)
{
	return audio_mode == QCII_AUDIO_CALL;
}

void qcii_note_time(uint32_t now_ms)
{
	tick_ms = now_ms;
}

bool qcii_quiet(bool selective)
{
	return selective && qcii_active() && !qcii_hold_open(tick_ms);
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

static void publish(uint8_t kind, uint16_t a, uint16_t b, uint32_t now)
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
	uint32_t s1, s2 = 0, ms = 0;
	uint8_t kind = 0;
	uint16_t a = 0, b = 0;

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
	out->a_hz = a;
	out->b_hz = b;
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
	uint16_t k;
	for (k = det[index].c0; k < det[index].cn; k++) {
		int64_t p = goertzel(x, coeff_tab[k]);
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
			s->miss = 0;
			return 0;
		}
		if (s->run < a_blocks) {
			if (heard < 0 && s->miss == 0) {
				s->miss = 1;
				return 0;
			}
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
			s->miss = 0;
			return 0;
		}
		if (is_a) {
			s->miss = 0;
			return 0;
		}
		if (heard < 0) {
			if (++s->miss > QCII_GAP_BLOCKS)
				s->state = ST_IDLE;
			return 0;
		}
		s->state = ST_IDLE;
		return 0;
	case ST_B:
		if (!is_b) {
			if (heard < 0 && s->miss == 0) {
				s->miss = 1;
				return 0;
			}
			s->state = ST_IDLE;
			return 0;
		}
		s->miss = 0;
		if (++s->run >= b_blocks) {
			s->state = ST_HOLD;
			s->miss = 0;
			return 1;
		}
		return 0;
	case ST_LONG:
		if (!is_a) {
			if (heard < 0 && s->miss == 0) {
				s->miss = 1;
				return 0;
			}
			s->state = ST_IDLE;
			return 0;
		}
		s->miss = 0;
		if (++s->run >= long_blocks) {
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
		int64_t p = tone_power(x, (uint8_t)i);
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
		heard = (int)det[best].hz;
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

static uint8_t audio_norm(uint8_t audio)
{
	return audio == QCII_AUDIO_CALL ? QCII_AUDIO_CALL : QCII_AUDIO_ALWAYS;
}

static uint8_t copy_edit(uint8_t *on, uint8_t *audio, qcii_slot_t *slots, qcii_times_t *times)
{
	uint8_t s1, s2 = 0;
	do {
		s1 = edit_seq;
		if (s1 & 1u)
			continue;
		if (on != NULL)
			*on = edit_on;
		if (audio != NULL)
			*audio = edit_audio;
		if (slots != NULL)
			memcpy(slots, edit_slots, sizeof edit_slots);
		if (times != NULL)
			*times = edit_times;
		s2 = edit_seq;
	} while (s1 != s2);
	return s1;
}

void qcii_program_load(uint8_t on, uint8_t audio, const qcii_slot_t *slots)
{
	qcii_slot_t tmp[QCII_SLOTS];
	uint8_t i;

	if (edit_seq != 0)
		return;
	memset(tmp, 0, sizeof tmp);
	if (slots != NULL) {
		memcpy(tmp, slots, sizeof tmp);
		for (i = 0; i < QCII_SLOTS; i++)
			clamp_slot(&tmp[i]);
	}
	edit_on = on ? 1u : 0u;
	edit_audio = audio_norm(audio);
	audio_mode = edit_audio;
	memcpy(edit_slots, tmp, sizeof edit_slots);
	configure(edit_on != 0, edit_slots, QCII_SLOTS);
}

void qcii_program_load_times(const qcii_times_t *times)
{
	if (edit_seq != 0)
		return;
	edit_times = norm_times(times);
	apply_times(&edit_times);
}

void qcii_program_get(uint8_t *on, uint8_t *audio, qcii_slot_t *slots)
{
	(void)copy_edit(on, audio, slots, NULL);
}

void qcii_program_get_times(qcii_times_t *out)
{
	(void)copy_edit(NULL, NULL, NULL, out);
}

void qcii_program_set(uint8_t on, uint8_t audio, const qcii_slot_t *slots)
{
	qcii_slot_t tmp[QCII_SLOTS];
	uint8_t i;

	memset(tmp, 0, sizeof tmp);
	if (slots != NULL)
		memcpy(tmp, slots, sizeof tmp);
	for (i = 0; i < QCII_SLOTS; i++)
		clamp_slot(&tmp[i]);
	edit_seq++;
	edit_on = on ? 1u : 0u;
	edit_audio = audio_norm(audio);
	memcpy(edit_slots, tmp, sizeof edit_slots);
	edit_dirty = 1;
	edit_pending = 1;
	edit_seq++;
}

void qcii_program_set_times(const qcii_times_t *times)
{
	qcii_times_t t = norm_times(times);
	edit_seq++;
	edit_times = t;
	edit_dirty = 1;
	edit_pending = 1;
	edit_seq++;
}

bool qcii_program_dirty(void)
{
	return edit_dirty != 0;
}

uint8_t qcii_program_capture(uint8_t *on, uint8_t *audio, qcii_slot_t *slots)
{
	return copy_edit(on, audio, slots, NULL);
}

uint8_t qcii_program_capture_all(uint8_t *on, uint8_t *audio, qcii_slot_t *slots, qcii_times_t *times)
{
	return copy_edit(on, audio, slots, times);
}

void qcii_program_apply(void)
{
	uint8_t on, audio, seq;
	qcii_slot_t slots[QCII_SLOTS];
	qcii_times_t times;

	if (!edit_pending)
		return;
	seq = copy_edit(&on, &audio, slots, &times);
	audio_mode = audio_norm(audio);
	apply_times(&times);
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
