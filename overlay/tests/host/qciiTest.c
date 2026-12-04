// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Open25-DM32 Contributors
// Quick Call II decoder against synthetic 8 kHz tones (core/radio/qcii.c).
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "radio/qcii.h"

static int fails;

static void check(int cond, const char *what)
{
	if (!cond) {
		printf("FAIL %s\n", what);
		fails++;
	}
}

static void tone(int16_t *dst, unsigned n, double hz, double amp, double *phase)
{
	unsigned i;
	for (i = 0; i < n; i++) {
		double s = amp * sin(*phase);
		if (s > 32767.0)
			s = 32767.0;
		if (s < -32767.0)
			s = -32767.0;
		dst[i] = (int16_t)lrint(s);
		*phase += 2.0 * M_PI * hz / 8000.0;
	}
}

/* Feed n seconds. Returns the first slot that matched, or -1. now_ms advances with the audio. */
static int play(double seconds, double hz, double amp, uint32_t *now, int *matched_at_ms)
{
	int16_t buf[256];
	double phase = 0.4;
	unsigned left = (unsigned)(seconds * 8000.0 + 0.5);
	int found = -1;

	while (left > 0) {
		unsigned n = left > 256 ? 256 : left;
		int slot;
		tone(buf, n, hz, amp, &phase);
		slot = qcii_feed(buf, n, *now);
		*now += n / 8;	/* 8 samples per ms */
		if (slot >= 0 && found < 0) {
			found = slot;
			if (matched_at_ms != NULL)
				*matched_at_ms = (int)*now;
		}
		left -= n;
	}
	return found;
}

static int play_pair(double a_s, double a_hz, double b_s, double b_hz, uint32_t *now)
{
	int at = -1;
	int slot = play(a_s, a_hz, 8000.0, now, &at);
	int slot_b;
	if (slot >= 0)
		return slot;
	slot_b = play(b_s, b_hz, 8000.0, now, &at);
	return slot_b;
}

static qcii_slot_t slot_two(uint16_t a, uint16_t b)
{
	qcii_slot_t s;
	memset(&s, 0, sizeof s);
	s.kind = QCII_TWO;
	s.a_hz = a;
	s.b_hz = b;
	return s;
}

static qcii_slot_t slot_long(uint16_t a)
{
	qcii_slot_t s;
	memset(&s, 0, sizeof s);
	s.kind = QCII_LONG;
	s.a_hz = a;
	s.b_hz = a;
	return s;
}

int main(void)
{
	qcii_slot_t slots[QCII_SLOTS];
	qcii_alert_t alert;
	char text[16];
	uint32_t now;
	int at;

	memset(slots, 0, sizeof slots);
	qcii_hz_text(732, text, sizeof text);
	check(strcmp(text, "732") == 0, "732 text");
	qcii_hz_text(1985, text, sizeof text);
	check(strcmp(text, "1985") == 0, "1985 text");
	qcii_hz_text(0, text, sizeof text);
	check(text[0] == 0, "blank hz");
	qcii_hz_text(100, text, sizeof text);
	check(text[0] == 0, "too low");

	/* 330.5 Hz for 1 s, then 539.0 Hz. The slot is the nearest whole Hz. The alert is during the second tone. */
	slots[0] = slot_two(331, 539);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 1000;
	at = -1;
	check(!qcii_busy(), "idle does not hold a scan");
	check(play(1.0, 330.5, 8000.0, &now, &at) < 0, "tone A alone does not match");
	check(qcii_busy(), "tone A holds a scan");
	check(!qcii_alert_get(&alert, now), "no alert yet");
	check(play(2.0, 539.0, 8000.0, &now, &at) == 0, "two-tone matches during B");
	check(!qcii_busy(), "a matched page lets a scan move on");
	check(at > 1000 + 1800 && at < 1000 + 3200, "match is during the second tone");
	check(qcii_alert_get(&alert, now) && alert.kind == QCII_TWO && alert.a_hz == 331 && alert.b_hz == 539, "alert tones");
	check(qcii_hold_open(now) && qcii_hold_open(now + 44000) && !qcii_hold_open(now + 46000), "speaker hold");
	check(qcii_feed(NULL, 0, now) < 0, "more of the same page does not alert again");

	/* A tone that is too short, or the wrong second tone, does not match. */
	qcii_reset();
	now = 5000;
	check(play_pair(0.4, 330.5, 3.0, 539.0, &now) < 0, "short first tone");
	check(!qcii_busy(), "a failed page does not hold a scan");
	qcii_reset();
	now = 9000;
	check(play_pair(1.0, 330.5, 3.0, 600.9, &now) < 0, "wrong second tone");

	/* A long tone is one frequency held. Four seconds is not enough; the alert comes after about 6.1 s. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_long(446);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 20000;
	check(play(4.0, 445.7, 8000.0, &now, &at) < 0, "long tone at 4 s");
	qcii_reset();
	now = 30000;
	at = -1;
	check(play(6.6, 445.7, 8000.0, &now, &at) == 0, "long tone matches");
	check(qcii_alert_get(&alert, now) && alert.kind == QCII_LONG && alert.a_hz == 446, "long alert");

	/* The same tone in both halves of a two-tone slot is the long tone, not a 1 s + 3 s page. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_two(446, 446);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 40000;
	check(play_pair(1.0, 445.7, 3.0, 445.7, &now) < 0, "equal tones are not a two-tone page");
	qcii_reset();
	now = 50000;
	check(play(6.6, 445.7, 8000.0, &now, &at) == 0, "equal tones match as a long tone");

	/* Adjacent codes stay apart, including a tone one percent high. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_long(289);
	slots[1] = slot_long(297);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 60000;
	check(play(6.6, 288.5, 8000.0, &now, &at) == 0, "288.5 matches its own slot");
	qcii_reset();
	now = 70000;
	check(play(6.6, 296.5, 8000.0, &now, &at) == 1, "296.5 matches its own slot");
	qcii_reset();
	now = 80000;
	check(play(6.6, 288.5 * 1.01, 8000.0, &now, &at) == 0, "one percent high still matches");

	/* High codes: ±1% is wider than one bin, so the offsets between the edges have to match too. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_long(1433);
	slots[1] = slot_long(2468);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 85000;
	{
		static const double off[] = { 0.99, 0.9925, 0.995, 0.9975, 1.0, 1.0025, 1.005, 1.0075, 1.01 };
		unsigned k;
		for (k = 0; k < sizeof off / sizeof off[0]; k++) {
			qcii_reset();
			check(play(6.6, 1433.4 * off[k], 8000.0, &now, &at) == 0, "1433.4 across one percent");
			qcii_reset();
			check(play(6.6, 2468.2 * off[k], 8000.0, &now, &at) == 1, "2468.2 across one percent");
		}
	}
	qcii_reset();
	check(play(6.6, 2468.2 * 1.025, 8000.0, &now, &at) < 0, "two and a half percent high does not match");

	/* Two slots with the same pair: the lowest index alerts, once. */
	memset(slots, 0, sizeof slots);
	slots[2] = slot_two(331, 539);
	slots[4] = slot_two(331, 539);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 90000;
	check(play_pair(1.0, 330.5, 2.0, 539.0, &now) == 2, "lowest slot wins");

	/* Noise, a quiet tone, and a second tone on top do not match. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_two(331, 539);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 100000;
	{
		int16_t buf[256];
		unsigned left = 8000 * 5;
		uint32_t nseed = 1;
		int slot = -1;
		while (left > 0) {
			unsigned n = left > 256 ? 256 : left;
			unsigned i;
			for (i = 0; i < n; i++) {
				nseed = nseed * 1103515245u + 12345u;
				buf[i] = (int16_t)((nseed >> 16) & 0x7fff) - 16384;
			}
			if (qcii_feed(buf, n, now) >= 0)
				slot = 0;
			now += n / 8;
			left -= n;
		}
		check(slot < 0, "noise");
	}
	qcii_reset();
	now = 120000;
	check(play_pair(1.2, 330.5, 2.0, 539.0, &now) == 0, "full level still matches after noise");
	memset(slots, 0, sizeof slots);
	slots[0] = slot_long(331);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 130000;
	check(play(6.6, 330.5, 200.0, &now, &at) < 0, "quiet tone");
	slots[0] = slot_two(331, 539);
	qcii_set_slots(true, slots, QCII_SLOTS);
	{
		int16_t buf[256];
		double p1 = 0.2, p2 = 1.0;
		unsigned left = 8000 * 2;
		int slot = -1;
		while (left > 0) {
			unsigned n = left > 256 ? 256 : left;
			unsigned i;
			int16_t a[256], b[256];
			tone(a, n, 330.5, 8000.0, &p1);
			tone(b, n, 1000.0, 8000.0, &p2);
			for (i = 0; i < n; i++) {
				int v = (int)a[i] + (int)b[i];
				if (v > 32767)
					v = 32767;
				if (v < -32767)
					v = -32767;
				buf[i] = (int16_t)v;
			}
			if (qcii_feed(buf, n, now) >= 0)
				slot = 0;
			now += n / 8;
			left -= n;
		}
		check(slot < 0, "two tones at once");
	}

	/* A partial first tone does not finish on the next channel. */
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 140000;
	check(play(0.9, 330.5, 8000.0, &now, &at) < 0, "partial");
	qcii_reset();
	check(play(2.0, 539.0, 8000.0, &now, &at) < 0, "reset drops the partial tone");

	/* Monitor off, then the screen's copy reaches the decoder on apply. */
	qcii_set_slots(false, slots, QCII_SLOTS);
	now = 150000;
	check(play_pair(1.0, 330.5, 2.0, 539.0, &now) < 0, "monitor off");
	slots[0] = slot_two(331, 539);
	qcii_program_set(1, QCII_AUDIO_CALL, slots);
	check(qcii_program_dirty(), "edit is dirty");
	qcii_program_apply();
	check(qcii_active() && qcii_calls_only(), "apply arms the decoder");
	now = 160000;
	check(play_pair(1.0, 330.5, 2.0, 539.0, &now) == 0, "applied slot matches");
	{
		uint8_t on = 0, audio = 0;
		qcii_slot_t got[QCII_SLOTS];
		uint8_t seq = qcii_program_capture(&on, &audio, got);
		check(on == 1 && audio == QCII_AUDIO_CALL && got[0].kind == QCII_TWO && got[0].a_hz == 331 &&
		      got[0].b_hz == 539, "capture");
		qcii_program_stored(seq);
		check(!qcii_program_dirty(), "stored");
	}

	/* Rearm after a second of silence and accept another page. */
	now = 170000;
	check(play_pair(1.0, 330.5, 2.0, 539.0, &now) < 0, "still holding the first page");
	check(play(1.2, 0.0, 0.0, &now, &at) < 0, "silence");
	check(play_pair(1.0, 330.5, 2.0, 539.0, &now) == 0, "rearmed");

	/* A pair that is not in the old Quick Call group table. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_two(732, 1985);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 180000;
	at = -1;
	check(play_pair(1.0, 732.0, 2.0, 1985.0, &now) == 0, "732 then 1985");
	check(qcii_alert_get(&alert, now) && alert.kind == QCII_TWO && alert.a_hz == 732 && alert.b_hz == 1985,
		"732 / 1985 alert");
	qcii_reset();
	now = 190000;
	check(play_pair(1.0, 732.0 * 0.99, 2.0, 1985.0 * 1.01, &now) == 0, "732 and 1985 at one percent");
	qcii_reset();
	now = 200000;
	check(play_pair(1.0, 732.0, 2.0, 2100.0, &now) < 0, "1985 does not accept 2100");

	/* Adjustable Tone A, Tone B, and Long tone times. */
	{
		qcii_times_t t = { 0, 0, 0 }, got;
		qcii_set_times(&t);
		qcii_get_times(&got);
		check(got.a_ds == QCII_A_DS_DEF && got.b_ds == QCII_B_DS_DEF && got.long_ds == QCII_LONG_DS_DEF,
		      "zero times fall back to defaults");

		t.a_ds = 1;
		t.b_ds = 99;
		t.long_ds = 5;
		qcii_set_times(&t);
		qcii_get_times(&got);
		check(got.a_ds == QCII_A_DS_MIN && got.b_ds == QCII_B_DS_MAX && got.long_ds == QCII_LONG_DS_MIN,
		      "out-of-range times clamp to limits");

		/* Shortened A/B (0.3 s / 0.5 s): 0.4 s A + 0.7 s B now matches (rejected at defaults). */
		t.a_ds = 3;
		t.b_ds = 5;
		t.long_ds = 30;
		qcii_program_set_times(&t);
		check(qcii_program_dirty(), "times edit marks dirty");
		qcii_program_apply();
		qcii_program_get_times(&got);
		check(got.a_ds == 3 && got.b_ds == 5 && got.long_ds == 30, "program times stored");

		memset(slots, 0, sizeof slots);
		slots[0] = slot_two(331, 539);
		qcii_set_slots(true, slots, QCII_SLOTS);
		now = 210000;
		check(play_pair(0.4, 330.5, 0.7, 539.0, &now) == 0, "short A/B matches with shortened times");

		/* Shortened Long tone (3.0 s): 3.4 s matches, 2.2 s rejected. */
		memset(slots, 0, sizeof slots);
		slots[0] = slot_long(446);
		qcii_set_slots(true, slots, QCII_SLOTS);
		now = 220000;
		check(play(2.2, 445.7, 8000.0, &now, &at) < 0, "2.2 s rejected for 3.0 s long tone");
		qcii_reset();
		now = 230000;
		check(play(3.4, 445.7, 8000.0, &now, &at) == 0, "3.4 s matches for 3.0 s long tone");

		/* Capture-all returns slots and times together. */
		{
			uint8_t on = 0, audio = 0;
			qcii_slot_t cap_slots[QCII_SLOTS];
			qcii_times_t cap_times;
			uint8_t seq = qcii_program_capture_all(&on, &audio, cap_slots, &cap_times);
			check(cap_times.a_ds == 3 && cap_times.b_ds == 5 && cap_times.long_ds == 30, "capture_all times");
			qcii_program_stored(seq);
			check(!qcii_program_dirty(), "capture_all stored");
		}

		/* Restore default times for remaining checks. */
		t.a_ds = QCII_A_DS_DEF;
		t.b_ds = QCII_B_DS_DEF;
		t.long_ds = QCII_LONG_DS_DEF;
		qcii_set_times(&t);
	}

	/* Single-block (128 ms) flutter/dropout during Tone A or Tone B does not abort the page,
	 * while two consecutive dropout blocks (256 ms) do. */
	memset(slots, 0, sizeof slots);
	slots[0] = slot_two(331, 539);
	qcii_set_slots(true, slots, QCII_SLOTS);
	now = 250000;
	check(play(0.5, 330.5, 8000.0, &now, &at) < 0, "first half of A");
	check(play(0.128, 0.0, 0.0, &now, &at) < 0, "1-block dropout in A");
	check(play(0.5, 330.5, 8000.0, &now, &at) < 0, "second half of A");
	check(play(0.9, 539.0, 8000.0, &now, &at) < 0, "first half of B");
	check(play(0.128, 0.0, 0.0, &now, &at) < 0, "1-block dropout in B");
	check(play(1.0, 539.0, 8000.0, &now, &at) == 0, "1-block flutter survives in A and B");

	qcii_reset();
	now = 260000;
	check(play(0.5, 330.5, 8000.0, &now, &at) < 0, "A before long dropout");
	check(play(0.30, 0.0, 0.0, &now, &at) < 0, "2+ block dropout aborts A");
	check(play(0.5, 330.5, 8000.0, &now, &at) < 0, "short tail of A");
	check(play(2.0, 539.0, 8000.0, &now, &at) < 0, "2+ block dropout prevents false match");

	/* Tone with CTCSS sub-audio bleed (103.5 Hz at 50% amplitude) still decodes cleanly at 60% ratio. */
	qcii_reset();
	now = 270000;
	{
		double pa = 0.1, pb = 0.2, pc = 0.3;
		int16_t buf[256], ta[256], tc[256];
		unsigned left = 8000 * 1;
		int matched = -1;
		while (left > 0) {
			unsigned n = left > 256 ? 256 : left, i;
			tone(ta, n, 330.5, 8000.0, &pa);
			tone(tc, n, 103.5, 4000.0, &pc);
			for (i = 0; i < n; i++)
				buf[i] = (int16_t)(ta[i] + tc[i]);
			if (qcii_feed(buf, n, now) >= 0)
				matched = 0;
			now += n / 8;
			left -= n;
		}
		left = 8000 * 2;
		while (left > 0) {
			unsigned n = left > 256 ? 256 : left, i;
			tone(ta, n, 539.0, 8000.0, &pb);
			tone(tc, n, 103.5, 4000.0, &pc);
			for (i = 0; i < n; i++)
				buf[i] = (int16_t)(ta[i] + tc[i]);
			if (qcii_feed(buf, n, now) >= 0)
				matched = 0;
			now += n / 8;
			left -= n;
		}
		check(matched == 0, "two-tone with 50% CTCSS bleed decodes");
	}

	if (fails == 0)
		printf("ok\n");
	else
		printf("%d failed\n", fails);
	return fails == 0 ? 0 : 1;
}
