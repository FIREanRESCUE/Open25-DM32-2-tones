// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2026 Open25-DM32 Contributors
// HR_C7000 FM receive audio (fm_rx_audio.c): the modem's own copy of its demodulated FM audio, 8 kHz, into a ring
// the radio task drains. APRS and the Quick Call II monitor share the ring, each with its own read cursor.
#ifndef HRC_FM_RX_AUDIO_H
#define HRC_FM_RX_AUDIO_H

#include <stdint.h>
#include <stdbool.h>
#include "config.h"
#include "modem/hrc7000/hrc7000.h"

#if CONFIG_APRS_RX || CONFIG_QCII
// Once, from the radio init, after the modem is attached
void hrc_fm_rx_attach(hrc7000_t *modem);
#else
static inline void hrc_fm_rx_attach(hrc7000_t *modem) { (void)modem; }
#endif

#if CONFIG_APRS_RX
// Start and stop (task level). Start takes the ring from the RTOS heap and fails without it, or without the DMR
// glue's system interrupt (CONFIG_DMR off). A second start while APRS is already reading fails. Paging may already
// be reading: that does not fail this start, and this stop does not free the ring out from under paging.
bool hrc_fm_rx_start(void);
void hrc_fm_rx_stop(void);
// Up to max samples since the last call (hal_afsk_t rx_read)
uint16_t hrc_fm_rx_read(int16_t *buf, uint16_t max);
// Halves taken and halves dropped because the ring was full
void hrc_fm_rx_stats(uint32_t *halves, uint32_t *dropped);
#endif

#if CONFIG_QCII
// Point the Quick Call II decoder at this ring. Call once from the modem glue, before the radio task listens.
void qcii_fm_bind(void);
// The board's receive routing while the decoder reads (optional, from the radio init): true before the tap starts,
// false after it stops. A board whose speaker path takes the FM audio off the modem's input while the squelch is
// open keeps it there meanwhile, or a page on a channel that plays its audio is never heard by the decoder.
void hrc_fm_rx_listen(void (*route)(bool on));
#endif

#endif
