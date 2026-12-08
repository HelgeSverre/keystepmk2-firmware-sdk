/* KeyStep MK2000: each track's program and bank select, sent on the track's channel (docs/MK2000.md,
 * Program select).
 *
 * A track with a program sends Bank Select MSB (CC 0) and LSB (CC 32), each unless set to Off, then
 * Program Change, back to back as one message so nothing comes between them (MIDI 1.0 Detailed
 * Specification 4.2.1, Bank Select: "the Program Change must be sent immediately after the Bank
 * Select pair"). It goes out when the pattern loads (start-up, a pattern picked or chained, Reload),
 * when the setting is edited, and, with Send program on Load + Play, on every Play from stopped.
 * Loading skips a channel that already has the same program from MK2000, so a pattern played after
 * itself does not make the synth reload its patch; an edit and Play always send.
 *
 * Two tracks on one channel with different settings would fight over the synth. The track whose
 * edit (its channel or its program) makes the clash is held: it sends nothing until an edit of its
 * own ends the clash. A held track's clash ending through another track's edit frees it too. */
#include "app.h"

static uint8_t sent[16][3];             /* per channel: program, MSB, LSB last sent; program 0 = unknown */

static int wants(const mk_track *t) { return t->program != 0; }

static int same_setting(const mk_track *a, const mk_track *b) {
    return a->program == b->program && a->bank_msb == b->bank_msb && a->bank_lsb == b->bank_lsb;
}

static int clashes(const mk_track *a, const mk_track *b) {
    return wants(a) && wants(b) && a->channel == b->channel && !same_setting(a, b);
}

static int clashes_sending(const mk_pattern *p, int track) {
    for (int u = 0; u < MK_TRACKS; u++)
        if (u != track && !(p->track[u].program_flags & MK_PROGRAM_HELD) && clashes(&p->track[track], &p->track[u])) return 1;
    return 0;
}

/* The track (0-3) that holds `track` back, or -1. */
int program_holder(const mk_pattern *p, int track) {
    const mk_track *t = &p->track[track];
    if (!(t->program_flags & MK_PROGRAM_HELD)) return -1;
    for (int u = 0; u < MK_TRACKS; u++)
        if (u != track && !(p->track[u].program_flags & MK_PROGRAM_HELD) && clashes(t, &p->track[u])) return u;
    return -1;
}

static void send_track(const mk_track *t, int always) {
    uint8_t *last = sent[t->channel & 15];
    if (!always && last[0] == t->program && last[1] == t->bank_msb && last[2] == t->bank_lsb) return;
    uint8_t out[8], *at = out, status = (uint8_t)(0xB0 | (t->channel & 15));
    if (t->bank_msb != MK_BANK_OFF) {
        *at++ = status;
        *at++ = 0;
        *at++ = t->bank_msb;
    }
    if (t->bank_lsb != MK_BANK_OFF) {
        *at++ = status;
        *at++ = 32;
        *at++ = t->bank_lsb;
    }
    *at++ = (uint8_t)(0xC0 | (t->channel & 15));
    *at++ = (uint8_t)(t->program - 1);
    app_send(out, (int)(at - out));
    last[0] = t->program;
    last[1] = t->bank_msb;
    last[2] = t->bank_lsb;
}

static int sends(const mk_track *t) { return wants(t) && !(t->program_flags & MK_PROGRAM_HELD); }

/* A pattern has become the one playing: start-up, a pattern picked, chained or reloaded. Also from
 * the engine's tick, right before the new pattern's first notes. */
void program_loaded(const mk_pattern *p) {
    uint32_t state = app_lock();
    for (int t = 0; t < MK_TRACKS; t++)
        if (sends(&p->track[t])) send_track(&p->track[t], 0);
    app_unlock(state);
}

/* Play from stopped, before MIDI Start: the tracks set to Load + Play. */
void program_play(const mk_pattern *p) {
    uint32_t state = app_lock();
    for (int t = 0; t < MK_TRACKS; t++)
        if (sends(&p->track[t]) && p->track[t].program_flags & MK_PROGRAM_ON_PLAY) send_track(&p->track[t], 1);
    app_unlock(state);
}

/* An edit of `track`'s channel, program or bank has ended: it is held if it now clashes with a track
 * that is not, other held tracks whose clash is over are freed, and what sends is sent. */
void program_edited(mk_pattern *p, int track) {
    uint32_t state = app_lock();
    mk_track *t = &p->track[track];
    t->program_flags &= (uint8_t)~MK_PROGRAM_HELD;
    if (clashes_sending(p, track)) t->program_flags |= MK_PROGRAM_HELD;
    for (int u = 0; u < MK_TRACKS; u++) {
        mk_track *other = &p->track[u];
        if (u == track || !(other->program_flags & MK_PROGRAM_HELD) || clashes_sending(p, u)) continue;
        other->program_flags &= (uint8_t)~MK_PROGRAM_HELD;  /* its clash is over */
        if (sends(other)) send_track(other, 0);
    }
    if (sends(t)) send_track(t, 1);
    app_unlock(state);
}

/* A loaded pattern keeps the holds it was saved with. Of two tracks that clash with neither held,
 * the higher is held; a held track that no longer clashes with one that sends is freed, the lower
 * first, so of two held tracks that only clash with each other the lower sends. */
void program_resolve(mk_pattern *p) {
    for (int t = 0; t < MK_TRACKS; t++)
        if (!wants(&p->track[t])) p->track[t].program_flags &= (uint8_t)~MK_PROGRAM_HELD;
    for (int t = 0; t < MK_TRACKS; t++)
        for (int u = t + 1; u < MK_TRACKS; u++)
            if (!((p->track[t].program_flags | p->track[u].program_flags) & MK_PROGRAM_HELD) && clashes(&p->track[t], &p->track[u]))
                p->track[u].program_flags |= MK_PROGRAM_HELD;
    for (int t = 0; t < MK_TRACKS; t++)
        if (p->track[t].program_flags & MK_PROGRAM_HELD && !clashes_sending(p, t))
            p->track[t].program_flags &= (uint8_t)~MK_PROGRAM_HELD;
}
