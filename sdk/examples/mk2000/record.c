/* KeyStep MK2000: live recording as a looper.
 *
 * A take is a recording of one track. Every take starts on a bar: Record while playing arms the
 * selected track, and the take begins at the next bar of the song (Record then Play counts a bar in
 * and begins on the first tick). A note played less than half a step before that bar is kept for
 * its first step instead of being lost.
 *
 * Free length: a track with no notes in any step and no length chosen (MK_TRACK_LENGTH_SET) starts
 * over at the bar as a 128-step track and grows as it is played. A second Record ends it on a bar:
 * the next one, or the one just gone if the press is less than half a beat after it. The track then
 * starts over at that bar with the length played, so it loops at once. A take with no notes puts the
 * track back as it was. A take reaching 128 steps ends there.
 *
 * Fixed length: any other track keeps its length. The first note of the take clears it (replace)
 * unless Overdub is on and the track has notes, and Undo brings back what it was. A second Record
 * ends the take at once.
 *
 * Selecting another track during a take ends it at the next bar (a free take) or at once, and the
 * new track's take begins at that bar. Its notes go only to the new track from the moment it is
 * selected. Stop ends a take at once: a free one with notes keeps them, rounded up to a bar. */
#include "app.h"

#define PREROLL_MAX 8

typedef struct {
    uint8_t phase;              /* TAKE_ */
    uint8_t track;
    uint8_t free;               /* free length */
    uint8_t length_before;      /* free: to put back if nothing is played */
    uint8_t flags_before, division_before, gate_before, swing_before;
    uint8_t started;            /* fixed: the first note has come and done what it does */
    uint32_t start, end;        /* song ticks: where it begins; where a finishing take ends */
} take;

static take active, closing;    /* the take keys go to; one ending at a bar after a track change */
static uint32_t last_tick;      /* the song tick seen last, for a take ended by Stop */
static uint8_t preroll[PREROLL_MAX], preroll_velocity[PREROLL_MAX], prerolls;

static mk_track *track_of(const take *k) { return &mk_engine_pattern()->track[k->track]; }

static uint32_t step_ticks(const mk_track *t) { return mk_div_ticks[t->division < MK_DIV_COUNT ? t->division : MK_DIV_16]; }

static int any_note(const mk_track *t, int n) {
    for (int s = 0; s < n; s++)
        if (mk_step_used(&t->step[s])) return 1;
    return 0;
}

static void changed(int track) {
    mk_engine_edited(track);
    app.dirty = 1;
    app.redraw = 1;
}

/* Arm `k` for the selected track, to begin at song tick `at`. */
static void arm(take *k, uint32_t at) {
    mk_track *t = &mk_engine_pattern()->track[app.track];
    *k = (take){ .phase = TAKE_ARMED, .track = app.track, .start = at };
    k->free = !(t->flags & MK_TRACK_LENGTH_SET) && !any_note(t, MK_STEPS);
    prerolls = 0;
    if (k->free) {
        app_snapshot();
        k->length_before = t->length;
        k->flags_before = t->flags;
        k->division_before = t->division;
        k->gate_before = t->gate;
        k->swing_before = t->swing;
        uint32_t state = app_lock();
        mk_steps_clear(t->step, MK_STEPS);
        if (app.settings.arp_on) {                      /* what the arp plays lands on its own grid */
            const mk_arp_settings *arp = &app.settings.arp;
            t->division = arp->division < MK_DIV_COUNT ? arp->division : MK_DIV_16;
            t->gate = arp->gate < 10 ? 10 : arp->gate > 90 ? 90 : arp->gate;
            t->swing = arp->swing < 50 ? 50 : arp->swing > 75 ? 75 : arp->swing;
        }
        app_unlock(state);
        mk_engine_restart_at(k->track, at, MK_STEPS, 0);
    } else if (!any_note(t, t->length)) {
        mk_engine_restart_at(k->track, at, 0, 0);       /* an empty track of a chosen length: on the bar */
    }
    changed(k->track);
}

/* A free take with nothing in it: the track as it was. */
static void put_back(take *k) {
    mk_track *t = track_of(k);
    uint32_t state = app_lock();
    mk_steps_clear(t->step, MK_STEPS);
    t->flags = k->flags_before;
    t->division = k->division_before;
    t->gate = k->gate_before;
    t->swing = k->swing_before;
    app_unlock(state);
    mk_engine_cancel_queued(k->track);
    mk_engine_set_length(k->track, k->length_before ? k->length_before : 16);
    changed(k->track);
}

/* The free take ends with `steps` steps: steps after them go, and it loops from `at`. at = 0: now. */
static void cut(take *k, int steps, uint32_t at) {
    mk_track *t = track_of(k);
    if (steps < 1) steps = 1;
    if (steps > MK_STEPS) steps = MK_STEPS;
    if (!any_note(t, steps)) {
        put_back(k);
        app_message("Nothing recorded");
        k->phase = TAKE_NONE;
        return;
    }
    if (at) mk_engine_restart_at(k->track, at, steps, 0);
    else mk_engine_set_length(k->track, steps);
    k->phase = at ? TAKE_FINISHING : TAKE_NONE;
    k->end = at;
    if (!at) {
        uint32_t state = app_lock();
        mk_steps_clear(t->step + steps, MK_STEPS - steps);
        app_unlock(state);
    }
    changed(k->track);
}

/* Ask a running take to end: a free one on a bar, a fixed one now. */
static void finish(take *k) {
    if (k->phase == TAKE_ARMED) {
        if (k->free) put_back(k);
        else mk_engine_cancel_queued(k->track);
        k->phase = TAKE_NONE;
        return;
    }
    if (k->phase != TAKE_ON) return;
    if (!k->free) {
        k->phase = TAKE_NONE;
        return;
    }
    uint32_t now = mk_engine_ticks(), step = step_ticks(track_of(k));
    uint32_t bar_gone = now / MK_BAR * MK_BAR;
    uint32_t end = now - bar_gone < MK_PPQN / 2 && bar_gone > k->start ? bar_gone : bar_gone + MK_BAR;
    if (end - k->start > MK_STEPS * step) end = k->start + MK_STEPS * step;
    int steps = (int)((end - k->start + step - 1) / step);
    cut(k, steps, end <= now ? 0 : end);
}

/* The take's track is no longer going to get notes; its end was settled by `finish`. */
static void ended(void) {
    if (active.phase == TAKE_NONE) app.recording = REC_OFF;
    app.redraw = 1;
}

/* ---- what ui.c calls ---- */

void record_live_start(void) {
    app.recording = REC_LIVE;
    if (!app.settings.keys_on_track) {                  /* Record from Home: the keys go to the track again */
        app.settings.keys_on_track = 1;
        app.settings_dirty = 1;
    }
    arm(&active, mk_engine_next_bar());
    app.redraw = 1;
}

void record_live_press(void) {
    if (active.phase == TAKE_FINISHING) return;
    finish(&active);
    ended();
}

int record_live_note(const uint8_t *notes, int n, uint8_t velocity) {
    take *k = &active;
    if (!mk_engine_playing()) return 0;                 /* still counting in */
    if (n) record_live_poll();                          /* the bar may have come since the last poll */
    if (k->phase == TAKE_ARMED) {                       /* just before the bar: kept for the first step */
        uint32_t now = mk_engine_ticks(), half = step_ticks(&mk_engine_pattern()->track[k->track]) / 2;
        if (k->start > now && k->start - now <= half)
            for (int i = 0; i < n && prerolls < PREROLL_MAX; i++) {
                preroll[prerolls] = notes[i];
                preroll_velocity[prerolls++] = velocity;
            }
        return 1;
    }
    if (k->phase != TAKE_ON && k->phase != TAKE_FINISHING) return 0;
    mk_track *t = track_of(k);
    if (!k->free && !k->started) {                      /* the first note: replace or overdub */
        k->started = 1;
        app_snapshot();
        if (!app.settings.overdub || !any_note(t, t->length)) {
            uint32_t state = app_lock();
            mk_steps_clear(t->step, MK_STEPS);
            app_unlock(state);
        }
    }
    int quantize = !(app.settings.options & MK_OPT_REC_UNQUANTIZED);
    for (int i = 0; i < n; i++) mk_engine_record(k->track, notes[i], velocity, quantize);
    app.dirty = 1;
    return 1;
}

/* Another track was selected: the take on the old one ends, one on the new one begins at the bar. */
void record_live_track_changed(void) {
    if (app.recording != REC_LIVE || active.track == app.track) return;
    uint32_t at = mk_engine_next_bar();
    if (closing.phase == TAKE_FINISHING) {              /* one ending already: settle it now */
        cut(&closing, track_of(&closing)->length, 0);
        closing.phase = TAKE_NONE;
    }
    take old = active;
    finish(&old);
    if (old.phase == TAKE_FINISHING) {
        closing = old;
        at = old.end;
    }
    if (mk_engine_playing()) arm(&active, at);
    else active.phase = TAKE_NONE;
    ended();
}

/* Transport stopped: a free take with notes keeps them, to the bar; one with none goes. */
void record_live_stop(void) {
    take *takes[2] = { &closing, &active };
    for (int i = 0; i < 2; i++) {
        take *k = takes[i];
        if (k->phase == TAKE_NONE) continue;
        if (k->free && k->phase == TAKE_ARMED) put_back(k);
        else if (k->free && k->phase == TAKE_ON) {
            uint32_t bars = (last_tick - k->start + MK_BAR - 1) / MK_BAR, step = step_ticks(track_of(k));
            cut(k, (int)((bars ? bars : 1) * MK_BAR / step), 0);
        } else if (k->free && k->phase == TAKE_FINISHING) {
            cut(k, track_of(k)->length, 0);             /* the restart waiting gave it its length */
        }
        k->phase = TAKE_NONE;
    }
    app.recording = REC_OFF;
    app.redraw = 1;
}

void record_live_poll(void) {
    if (!mk_engine_playing()) return;
    uint32_t now = mk_engine_ticks();
    last_tick = now;
    take *takes[2] = { &closing, &active };
    for (int i = 0; i < 2; i++) {
        take *k = takes[i];
        if (k->phase == TAKE_ARMED && (now > k->start || k->start == 0)) {
            k->phase = TAKE_ON;
            app.redraw = 1;
            if (k == &active && prerolls) {
                record_live_note(preroll, 0, 0);        /* starts a fixed take as its first note would */
                for (int p = 0; p < prerolls; p++) record_live_note(&preroll[p], 1, preroll_velocity[p]);
                prerolls = 0;
            }
        }
        if (k->phase == TAKE_ON && k->free) {           /* full: it ends here */
            uint32_t full = k->start + MK_STEPS * step_ticks(track_of(k));
            if (now >= full) {
                cut(k, MK_STEPS, 0);
                k->phase = TAKE_NONE;
                if (k == &active) ended();
            }
        }
        if (k->phase == TAKE_FINISHING && now > k->end && !mk_engine_restart_waiting(k->track)) {
            mk_track *t = track_of(k);
            uint32_t state = app_lock();
            mk_steps_clear(t->step + t->length, MK_STEPS - t->length);
            app_unlock(state);
            k->phase = TAKE_NONE;
            changed(k->track);
            if (k == &active) ended();
        }
    }
}

int record_phase(void) { return app.recording == REC_LIVE ? active.phase : TAKE_NONE; }
int record_track(void) { return active.track; }
int record_closing(void) { return closing.phase == TAKE_FINISHING ? closing.track : -1; }

/* Steps a free take has so far, for the display; 0 when not in one. */
int record_free_steps(int track) {
    const take *k = active.track == track && active.free ? &active : closing.track == track && closing.free ? &closing : 0;
    if (!k || (k->phase != TAKE_ON && k->phase != TAKE_FINISHING) || !mk_engine_playing()) return 0;
    uint32_t now = mk_engine_ticks(), step = step_ticks(track_of(k));
    if (k->phase == TAKE_FINISHING) return (int)((k->end - k->start + step - 1) / step);
    int steps = (int)((now - k->start) / step + 1);
    return steps > MK_STEPS ? MK_STEPS : steps;
}
