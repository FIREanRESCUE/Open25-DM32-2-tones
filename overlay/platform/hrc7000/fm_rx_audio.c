// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2026 Open25-DM32 Contributors
// HR_C7000 FM receive audio (fm_rx_audio.h). In FM the modem writes its demodulated audio into two 256-sample halves
// of its RX RAM in turn and raises system interrupt bit 14 as each fills (every 32 ms). The DMR glue owns that
// interrupt and calls half_ready for the bit; it copies the half into the ring. The radio task polls every 25 ms, so
// the ring holds four halves (128 ms) for a late poll. The ring comes from the RTOS heap only while someone is
// listening: static RAM is short on these radios.
//
// APRS and the Quick Call II monitor each have a cursor. A half is dropped only when the reader furthest behind has
// no room for it, and a reader that is not running does not hold the ring. Starting snaps that reader to the newest
// sample so it does not decode audio from before it was listening.
#include "config.h"
#if CONFIG_APRS_RX || CONFIG_QCII
#include "fm_rx_audio.h"
#include "dmr_glue.h"
#include "platform.h"
#include "FreeRTOS.h"
#if CONFIG_QCII
#include "radio/qcii.h"
#endif

#define RING_HALVES	4u
#define RING		(RING_HALVES * HRC7000_FM_RX_SAMPLES)	// samples, a power of two

static hrc7000_t *modem;
static int16_t *ring;
static volatile uint16_t head, tail, tap_tail;	// free running, in samples
static volatile uint8_t aprs_on, tap_on;
static volatile uint32_t halves, dropped;

static HRC_RAMFUNC void half_ready(void)
{
	uint16_t behind = 0;
	/* In the ISR itself: this function runs from RAM, and a call out to flash is not safe here. */
	if (aprs_on) {
		uint16_t n = (uint16_t)(head - tail);
		if (n > behind)
			behind = n;
	}
	if (tap_on) {
		uint16_t n = (uint16_t)(head - tap_tail);
		if (n > behind)
			behind = n;
	}
	if (behind > RING - HRC7000_FM_RX_SAMPLES) {
		dropped++;	// the furthest reader hasn't taken this half: keep what is there
		return;
	}
	if (hrc7000_fm_rx_audio(modem, &ring[head & (RING - 1u)]) != 0) {
		head = (uint16_t)(head + HRC7000_FM_RX_SAMPLES);
		halves++;
	}
}

static bool ring_up(void)
{
	if (ring != NULL)
		return true;
	if (modem == NULL)
		return false;
	ring = pvPortMalloc(RING * sizeof(int16_t));
	if (ring == NULL)
		return false;
	head = tail = tap_tail = 0;
	if (!hrc_dmr_fm_rx_hook(half_ready)) {
		vPortFree(ring);
		ring = NULL;
		return false;
	}
	hrc7000_fm_rx_audio_irq(modem, true);
	return true;
}

static void ring_down_if_idle(void)
{
	if (aprs_on || tap_on || ring == NULL)
		return;
	hrc7000_fm_rx_audio_irq(modem, false);
	hrc_dmr_fm_rx_hook(NULL);	// after this the interrupt no longer touches the ring
	vPortFree(ring);
	ring = NULL;
}

static uint16_t copy_from(volatile uint16_t *cursor, int16_t *buf, uint16_t max)
{
	uint16_t t, n, i;
	if (ring == NULL)
		return 0;
	t = *cursor;
	n = (uint16_t)(head - t);
	if (n > max)
		n = max;
	for (i = 0; i < n; i++)
		buf[i] = ring[(uint16_t)(t + i) & (RING - 1u)];
	hrc_barrier();
	*cursor = (uint16_t)(t + n);
	return n;
}

void hrc_fm_rx_attach(hrc7000_t *m)
{
	modem = m;
}

#if CONFIG_APRS_RX
bool hrc_fm_rx_start(void)
{
	if (aprs_on || !ring_up())
		return false;
	tail = head;
	hrc_barrier();
	aprs_on = 1;
	return true;
}

void hrc_fm_rx_stop(void)
{
	if (!aprs_on)
		return;
	aprs_on = 0;
	hrc_barrier();
	ring_down_if_idle();
}

uint16_t hrc_fm_rx_read(int16_t *buf, uint16_t max)
{
	if (!aprs_on)
		return 0;
	return copy_from(&tail, buf, max);
}

void hrc_fm_rx_stats(uint32_t *h, uint32_t *d)
{
	*h = halves;
	*d = dropped;
}
#endif

#if CONFIG_QCII
static void (*tap_route)(bool on);

void hrc_fm_rx_listen(void (*route)(bool on))
{
	tap_route = route;
}

// Started while already reading (the radio retuned): the same tap from the newest sample on, so nothing of the
// channel just left is decoded and the board's routing stays as it is.
static bool tap_start(void)
{
	if (tap_on) {
		tap_tail = head;
		return true;
	}
	if (tap_route != NULL)
		tap_route(true);
	if (!ring_up()) {
		if (tap_route != NULL)
			tap_route(false);
		return false;
	}
	tap_tail = head;
	hrc_barrier();
	tap_on = 1;
	return true;
}

static void tap_stop(void)
{
	if (!tap_on)
		return;
	tap_on = 0;
	hrc_barrier();
	ring_down_if_idle();
	if (tap_route != NULL)
		tap_route(false);
}

static uint16_t tap_read(int16_t *buf, uint16_t max)
{
	if (!tap_on)
		return 0;
	return copy_from(&tap_tail, buf, max);
}

void qcii_fm_bind(void)
{
	qcii_audio_bind(tap_start, tap_stop, tap_read);
}
#endif
#endif
