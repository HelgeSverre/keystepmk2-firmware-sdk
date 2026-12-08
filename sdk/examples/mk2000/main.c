/* KeyStep MK2000: start-up, the sequencer's clock and what it follows, and where MIDI goes.
 * See docs/MK2000.md. */
#include "app.h"

void *memcpy(void *to, const void *from, size_t n);

app_state app;

const char ks_version[] = "0.1.0.0";         /* what the SysEx version request answers */
const char ks_usb_product[] = "KeyStep MK2000";

static mk_pattern buffers[3];           /* two the engine alternates between, one to load and save through */
#define SCRATCH (&buffers[2])
static mk_track undo;
static uint8_t undo_track = 0xFF;
static mk_track originals[MK_TRACKS];   /* Mutate: each track as it was before its first variation */
static uint8_t mutated;                 /* a bit per track that is a variation now */
static volatile uint8_t switched;
static volatile uint32_t ticks;
static uint32_t period_rest;
static uint8_t clocks;
static uint32_t settings_changed_at;
static uint8_t chain_running, chain_at;        /* Play started the chain; the entry playing or waiting */
static uint32_t chain_due;                      /* the song tick the waiting entry takes over at */

uint32_t app_lock(void) {
    uint32_t state;
    __asm__ volatile("mrs %0, primask\n cpsid i" : "=r"(state));
    return state;
}

void app_unlock(uint32_t state) {
    if (!(state & 1)) __asm__ volatile("cpsie i");
}

enum { TO_DIN = 1, TO_USB = 2 };

/* A whole message at a time: the engine sends from the timer interrupt, the keys and the thru
 * from the main loop, and their bytes must not mix. */
static void send_to(int to, const uint8_t *bytes, int n) {
    uint32_t state = app_lock();
    for (int i = 0; i < n; i++) {
        if (to & TO_DIN) ks_midi_send_byte(bytes[i]);
        if (to & TO_USB) ks_usb_midi_send_byte(bytes[i]);
    }
    app_unlock(state);
}

static void send(const uint8_t *bytes, int n) { send_to(TO_DIN | TO_USB, bytes, n); }

void app_send(const uint8_t *bytes, int n) { send(bytes, n); }

/* Every note of the tracks, the keys and the arp goes out through here, and several of them can
 * hold the same note on the same channel: a track playing the note a key is holding, two tracks
 * on one channel. A receiver knows a note only as on or off, so the note off goes out when the
 * last holder lets go, not the first; a note struck while it is already held is ended and started
 * again so that the new attack is heard.
 *
 * Whatever plays on track 1's channel also plays on the CV outputs (cv.c). */
static uint8_t holders[16][128];

void app_note(uint8_t channel, uint8_t note, uint8_t velocity) {
    uint8_t on[3] = { (uint8_t)(0x90 | channel), note, velocity }, off[3] = { (uint8_t)(0x80 | channel), note, 0 };
    uint8_t *held = &holders[channel & 15][note & 127];
    uint32_t state = app_lock();
    if (velocity) {
        if (*held) send(off, 3);
        if (*held < 255) (*held)++;
        send(on, 3);
    } else if (*held && !--*held) {
        send(off, 3);
    }
    app_unlock(state);
    if (channel == mk_engine_pattern()->track[0].channel) cv_note(note, velocity);
}

uint8_t app_keys_channel(void) {
    if (app.settings.keys_on_track || app.recording) return mk_engine_pattern()->track[app.track].channel;
    return app.settings.home_channel;
}

int app_scale(int *root) {
    const mk_pattern *p = mk_engine_pattern();
    int own = p->scale != MK_PATTERN_SCALE_GLOBAL;
    int scale = own ? p->scale : app.settings.scale;
    *root = (own ? p->root : app.settings.root) % 12;
    if (own && scale == MK_PATTERN_SCALE_USER) return MK_SCALE_USER(p->user_scale ? p->user_scale : 0xFFF);
    return scale < MK_SCALE_COUNT ? scale : MK_SCALE_OFF;       /* MK_PATTERN_SCALE_OFF too */
}

static void copy_text(char *to, const char *from, int room) {
    int i = 0;
    for (; from && from[i] && i < room - 1; i++) to[i] = from[i];
    to[i] = 0;
}

void app_overlay(const char *title, const char *value, int queued) {
    copy_text(app.overlay_title, title, (int)sizeof app.overlay_title);
    copy_text(app.overlay_value, value, (int)sizeof app.overlay_value);
    app.overlay_queued = (uint8_t)(queued != 0);
    app.message = app.overlay_value;
    app.message_until = ks_millis() + 1200;
    app.redraw = 1;
}

void app_message(const char *text) { app_overlay(0, text, 0); }

uint32_t app_beat_phase(void) { return ticks % MK_PPQN; }

/* ---- what the engine sends ---- */

static void engine_note(int track, uint8_t channel, uint8_t note, uint8_t velocity) {
    (void)track;
    app_note(channel, note, velocity);
}

static void engine_controller(int track, uint8_t channel, int which, uint8_t value) {
    (void)track;
    uint8_t message[3] = { 0, 0, value };
    int n = 3;
    if (which == MK_CTL_BEND) {
        message[0] = (uint8_t)(0xE0 | channel);
    } else if (which == MK_CTL_PRESSURE) {
        message[0] = (uint8_t)(0xD0 | channel);
        message[1] = value;
        n = 2;
    } else {
        message[0] = (uint8_t)(0xB0 | channel);
        message[1] = which == MK_CTL_MOD ? 1 : 64;
    }
    send(message, n);
}

static void engine_realtime(uint8_t byte) {
    send(&byte, 1);
    if (byte == 0xFA) {
        clocks = 0;
        ks_sync_out(KS_SYNC_RUN, 1);
    } else if (byte == 0xFC) {
        ks_sync_out(KS_SYNC_RUN, 0);
        ks_sync_out(KS_SYNC_CLOCK, 0);
        cv_stop();
    } else if (byte == 0xF8) {                          /* the sync output: one pulse per sixteenth */
        if (clocks == 0) ks_sync_out(KS_SYNC_CLOCK, 1);
        if (clocks == 3) ks_sync_out(KS_SYNC_CLOCK, 0);
        clocks = (uint8_t)((clocks + 1) % 6);
    }
}

/* A pattern has taken over (from the tick, before its first notes, or at once while stopped): its
 * programs go out first. */
static void engine_switched(void) {
    program_loaded(mk_engine_pattern());
    switched = 1;
}

static uint32_t engine_random(void) {
    static uint32_t x = 0x2545F491;
    x ^= ks_micros16();
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return x;
}

uint32_t app_random(void) { return engine_random(); }

/* The arp plays where the keys were pointing when each note started. */
static uint8_t arp_channel[128];

/* What the arp plays while a take is recording goes into it: from the interrupt to the main loop
 * through this queue, since recording takes the engine's lock and Undo's copy. */
static volatile uint8_t arp_taken[16][2], arp_head, arp_tail;

int app_take_arp_note(uint8_t *note, uint8_t *velocity) {
    if (arp_tail == arp_head) return 0;
    *note = arp_taken[arp_tail % 16][0];
    *velocity = arp_taken[arp_tail % 16][1];
    arp_tail++;
    return 1;
}

static volatile uint32_t arp_until;                     /* Arp To Seq: no new arp notes from this tick; 0 = none */

uint32_t app_arp_until(uint32_t tick) {
    if (tick == UINT32_MAX) arp_until = 0;
    else if (tick) arp_until = tick;
    return arp_until;
}

static void arp_note(uint8_t note, uint8_t velocity) {
    if (velocity && arp_until && mk_engine_ticks() >= arp_until) return;   /* the track plays them now */
    if (velocity) arp_channel[note] = app_keys_channel();
    if (velocity && app.recording == REC_LIVE && (uint8_t)(arp_head - arp_tail) < 16) {
        arp_taken[arp_head % 16][0] = note;
        arp_taken[arp_head % 16][1] = velocity;
        arp_head++;
    }
    app_note(arp_channel[note], note, velocity);
}

static const mk_arp_io arp_io = { arp_note, engine_random };

static const mk_engine_io io = { engine_note, engine_controller, engine_realtime, engine_switched, engine_random };

/* ---- the clock: its own, or one it follows ---- */

static volatile uint8_t source = MK_SYNC_INTERNAL;     /* where the ticks come from now */
static uint8_t source_setting = 0xFF;                  /* the setting `source` was last set from */
static volatile uint32_t heard_at;                     /* ks_micros() of the last pulse from `source` */
static volatile uint8_t transport;                     /* Start or Stop from `source`, for the main loop */
#define SILENT_US 2000000u      /* this long without a pulse: Auto goes back to its own clock */

static volatile uint16_t count_in;                     /* ticks of the count-in still to go */

/* The count-in ends in the interrupt, so the first step falls exactly on the bar. */
static void play_tick(void) {
    ticks++;
    if (count_in && !--count_in) {
        ticks = 0;
        mk_engine_start();
        mk_arp_sync();
    }
    mk_engine_tick();
    mk_arp_tick();
}

static uint32_t tempo_tenths(void) {
    uint32_t tempo = mk_engine_pattern()->tempo;
    return tempo < 300 ? 300 : tempo;
}

/* 96 ticks per quarter note. The period in microseconds is 6,250,000 / tempo (tempo in tenths of
 * a BPM); the remainder is carried so the tempo does not drift. */
static void tick(void) {
    if (source != MK_SYNC_INTERNAL) {
        mk_clock_timer();
        return;
    }
    uint32_t tempo = tempo_tenths(), total = 6250000u + period_rest;
    ks_timer_period(total / tempo);
    period_rest = total % tempo;
    play_tick();
}

static void restart_timer(uint32_t period_us) { ks_timer_start(period_us, tick); }

static const mk_clock_io clock_io = { play_tick, restart_timer };

static int per_pulse(uint8_t from) { return from == MK_SYNC_JACK ? MK_PPQN / 4 : MK_PPQN / 24; }

/* Interrupts off. */
static void follow(uint8_t from) {
    if (source == from) return;
    source = from;
    heard_at = ks_micros();
    if (from == MK_SYNC_INTERNAL) {
        mk_clock_follow(0, 0);
        period_rest = 0;
        ks_timer_start(6250000u / tempo_tenths(), tick);
    } else {
        mk_clock_follow(per_pulse(from), 6250000u / tempo_tenths() * (uint32_t)per_pulse(from));
    }
}

/* Auto takes the first port that sends a clock or Start while it runs on its own clock. An
 * unplugged sync jack reads the sync output in the emulator's model, so the jack only counts while
 * that is quiet. (On a unit the self-test saw no such loop: docs/SELFTEST.md.) */
static int takes(uint8_t from) {
    if (source == from) return 1;
    return app.settings.sync_source == MK_SYNC_AUTO && source == MK_SYNC_INTERNAL &&
           (from != MK_SYNC_JACK || !mk_engine_playing());
}

/* For reading: 16 times the mean interval over the last half second or more, which the jitter of
 * single pulses hardly moves. */
static volatile uint32_t mean_interval;
static uint32_t mean_since, mean_pulses;

static void pulse(uint8_t from) {
    if (!takes(from)) return;
    if (source != from) mean_interval = mean_pulses = 0;
    follow(from);
    heard_at = ks_micros();
    if (!mean_pulses++) {
        mean_since = heard_at;
    } else if (heard_at - mean_since >= 500000u) {
        mean_interval = (heard_at - mean_since) / (mean_pulses - 1) * 16 + (heard_at - mean_since) % (mean_pulses - 1) * 16 / (mean_pulses - 1);
        mean_since = heard_at;
        mean_pulses = 1;
    }
    mk_clock_pulse(heard_at);
}

void ks_sync_clock_in(void) { pulse(MK_SYNC_JACK); }

static void thru_realtime(int port, uint8_t byte);

/* Start and Stop play nothing until the main loop has acted on them; the clocks in between are
 * counted. Continue starts from the top as well: there is no song position. */
void ks_midi_realtime(int port, uint8_t byte) {
    uint8_t from = port == KS_MIDI_USB ? MK_SYNC_USB : MK_SYNC_DIN;
    if (byte == 0xF8) {
        pulse(from);
    } else if (byte == 0xFA || byte == 0xFB) {
        if (!takes(from)) return;
        follow(from);
        heard_at = ks_micros();
        mk_clock_arm();
        mk_clock_hold(1);
        transport = 0xFA;
    } else if (byte == 0xFC) {
        if (source != from) return;
        mk_clock_hold(1);
        transport = 0xFC;
    } else {
        thru_realtime(port, byte);
    }
}

int app_external_tempo(void) {
    uint8_t from = source;
    if (from == MK_SYNC_INTERNAL) return -1;
    uint32_t interval = mk_clock_interval();
    if (!interval || ks_micros() - heard_at > SILENT_US) return 0;
    uint32_t shown = mean_interval ? mean_interval : interval * 16;
    return (int)((100000000u * (uint32_t)per_pulse(from) + shown / 2) / shown);
}

static void start(void);

static void sync_poll(void) {
    uint32_t state = app_lock();
    if (app.settings.sync_source != source_setting) {
        source_setting = app.settings.sync_source;
        follow(source_setting == MK_SYNC_AUTO || source_setting >= MK_SYNC_COUNT ? MK_SYNC_INTERNAL : source_setting);
    }
    if (source_setting == MK_SYNC_AUTO && source != MK_SYNC_INTERNAL && ks_micros() - heard_at > SILENT_US)
        follow(MK_SYNC_INTERNAL);       /* still playing, if it was, at the pattern's tempo */
    uint8_t request = transport;
    transport = 0;
    app_unlock(state);
    static uint8_t drawn_source;
    static uint32_t drawn_at;
    uint32_t now = ks_millis();
    if (source != drawn_source || (source != MK_SYNC_INTERNAL && now - drawn_at >= 250)) {
        drawn_source = source;                          /* the tempo shown follows the clock while stopped */
        drawn_at = now;
        app.redraw = 1;
    }
    if (request == 0xFA) start();
    else if (request == 0xFC) app_stop();
    if (!request) return;
    state = app_lock();
    mk_clock_hold(0);
    app_unlock(state);
    app.redraw = 1;
}

/* ---- thru and merge: whole messages from the inputs, in between the sequencer's own ---- */

#define THRU_MAX 128            /* the longest SysEx passed on; longer ones are dropped */
#define THRU_WAIT_MS 100        /* how long a message waits for room at the outputs */
#define THRU_SPARE 32           /* room left in the output buffers for the sequencer */

typedef struct {
    uint8_t running;            /* the channel status for running status, or 0 */
    uint8_t need;               /* bytes of the message being gathered, status included */
    uint8_t len;                /* gathered so far; 0 = none */
    uint8_t sysex, dropping;    /* inside F0 ... F7; it is too long to pass on */
    uint8_t ready;              /* msg is whole and waits for room */
    uint32_t since;
    uint8_t msg[THRU_MAX];
} thru_port;

static thru_port din_in, usb_in;

static int thru_to(int port) {
    if (port == KS_MIDI_DIN) return app.settings.din_thru ? TO_DIN | TO_USB : 0;
    return app.settings.usb_thru ? TO_DIN : 0;
}

/* Clock, Start, Continue and Stop are never passed on: MK2000 sends its own, from the ticks. */
static void thru_realtime(int port, uint8_t byte) {
    int to = thru_to(port);
    if (to && byte != 0xF9 && byte != 0xFD) send_to(to, &byte, 1);
}

static int data_bytes(uint8_t status) {
    if (status < 0xF0) return (status & 0xE0) == 0xC0 ? 1 : 2;
    return status == 0xF2 ? 2 : status == 0xF1 || status == 0xF3 ? 1 : 0;
}

/* One byte from an input; 1 when it completes a message. */
static int gather(thru_port *p, uint8_t b) {
    if (b >= 0xF8) return 0;                            /* real time: passed on as it came in */
    if (b == 0xF0) {
        p->running = 0;
        p->sysex = 1;
        p->dropping = 0;
        p->msg[0] = b;
        p->len = 1;
        return 0;
    }
    if (p->sysex && b == 0xF7) {
        p->sysex = 0;
        if (!p->dropping) {
            p->msg[p->len++] = b;
            return 1;
        }
        p->len = 0;
        return 0;
    }
    if (b & 0x80) {                                     /* any other status ends a SysEx left open */
        p->sysex = 0;
        p->running = b < 0xF0 ? b : 0;
        if (b == 0xF4 || b == 0xF5 || b == 0xF7) {      /* undefined, or an end with no start */
            p->len = 0;
            return 0;
        }
        p->need = (uint8_t)(1 + data_bytes(b));
        p->msg[0] = b;
        p->len = 1;
        return p->need == 1;
    }
    if (p->sysex) {
        if (p->len < THRU_MAX - 1) p->msg[p->len++] = b;
        else p->dropping = 1;
        return 0;
    }
    if (!p->len) {
        if (!p->running) return 0;                      /* data with no status to go with it */
        p->msg[0] = p->running;
        p->need = (uint8_t)(1 + data_bytes(p->running));
        p->len = 1;
    }
    p->msg[p->len++] = b;
    return p->len >= p->need;
}

static int room(int to, int n) {
    if ((to & TO_DIN) && ks_midi_tx_free() < n + THRU_SPARE) return 0;
    if ((to & TO_USB) && ks_usb_ready() && ks_usb_midi_tx_free() < n + THRU_SPARE) return 0;
    return 1;
}

/* Arturia's requests from the host are for this unit (sdk/src/sysex.c answers them). */
static int for_us(const thru_port *p) {
    return p->msg[0] == 0xF0 && p->len > 4 && p->msg[1] == 0x00 && p->msg[2] == 0x20 && p->msg[3] == 0x6B;
}

static void thru_poll(thru_port *p, int port) {
    int to = thru_to(port);
    uint32_t now = ks_millis();
    for (int n = 0; n < 64; n++) {
        if (p->ready) {
            if (!to || (!room(to, p->len) && now - p->since >= THRU_WAIT_MS)) {
                p->ready = p->len = 0;          /* dropped */
            } else if (room(to, p->len)) {
                send_to(to, p->msg, p->len);
                p->ready = p->len = 0;
            } else {
                return;                         /* the input waits in the SDK's buffer meanwhile */
            }
        }
        int b = port == KS_MIDI_DIN ? ks_midi_get() : ks_usb_midi_get();
        if (b < 0) return;
        if (!to) {
            p->running = p->len = p->sysex = 0;
            continue;
        }
        if (!gather(p, (uint8_t)b)) continue;
        if (port == KS_MIDI_USB && for_us(p)) {
            p->len = 0;
            continue;
        }
        p->ready = 1;
        p->since = now;
    }
}

/* ---- patterns ---- */

static mk_pattern *spare(void) { return mk_engine_pattern() == &buffers[0] ? &buffers[1] : &buffers[0]; }

/* An empty slot keeps the tempo, channels and programs you had: the same synths are plugged in. */
static void load_or_new(int slot, mk_pattern *into, const mk_pattern *like) {
    if (mk_store_load(slot, into) != MK_STORE_OK) {
        mk_pattern_init(into);
        if (like) {
            into->tempo = like->tempo;
            for (int t = 0; t < MK_TRACKS; t++) {
                mk_track *track = &into->track[t];
                const mk_track *was = &like->track[t];
                track->channel = was->channel;
                track->program = was->program;
                track->bank_msb = was->bank_msb;
                track->bank_lsb = was->bank_lsb;
                track->program_flags = was->program_flags;
            }
        }
    }
    program_resolve(into);
}

static void change_to(int slot, int now, uint32_t at) {
    mk_pattern *playing = mk_engine_pattern(), *next = spare();
    load_or_new(slot, SCRATCH, playing);
    if (mk_engine_playing() && app.settings.tempo_follows_pattern != 1) SCRATCH->tempo = playing->tempo;
    if (app.settings.tempo_follows_pattern == 2) SCRATCH->tempo = playing->tempo;
    uint32_t state = app_lock();                        /* the engine may be about to take `next` over */
    memcpy(next, SCRATCH, sizeof *next);
    app.pending_slot = (uint8_t)slot;
    app_unlock(state);
    if (at) mk_engine_switch_at(next, at);
    else mk_engine_switch(next, now);               /* now = 0: at the next bar */
    app.redraw = 1;
}

void app_select_slot(int slot) {
    if (app.chain.on) {
        app.chain.on = 0;
        app.chain_dirty = 1;
    }
    chain_running = 0;
    change_to(slot, !mk_engine_playing() || app.settings.pattern_change == 1, 0);
}

/* ---- chains ---- */

static void chain_load(int bank) {
    if (app.chain_dirty) app_chain_save();
    app.chain_bank = (uint8_t)bank;
    int valid = mk_store_load_chain(bank, &app.chain) == MK_STORE_OK && app.chain.count <= MK_CHAIN_MAX;
    for (int i = 0; valid && i < app.chain.count; i++) valid = app.chain.pattern[i] < 16;
    if (!valid) app.chain = (mk_chain){ 0 };
}

void app_chain_save(void) {
    int result = mk_store_save_chain(app.chain_bank, &app.chain);
    app.chain_dirty = 0;
    if (result != MK_STORE_OK) app_message(result == MK_STORE_FULL ? "Memory Full" : "Save Failed");
}

/* How long a chain entry plays: the Chain phrase setting, or on Auto its longest track rounded up
 * to whole bars, so every track has played through at least once. */
static uint32_t phrase_of(const mk_pattern *p) {
    int phrase = (app.settings.options & MK_OPT_PHRASE) >> MK_OPT_PHRASE_SHIFT;
    if (phrase >= 1 && phrase <= 5) return (uint32_t)MK_BAR << (phrase - 1);
    uint32_t longest = 1;
    for (int t = 0; t < MK_TRACKS; t++) {
        const mk_track *track = &p->track[t];
        uint32_t ticks = (uint32_t)track->length * mk_div_ticks[track->division < MK_DIV_COUNT ? track->division : MK_DIV_16];
        if (ticks > longest) longest = ticks;
    }
    return (longest + MK_BAR - 1) / MK_BAR * MK_BAR;
}

/* The entry that was waiting has taken over: queue the one after it, a phrase after the tick this
 * one took over at. The same pattern twice in a row is queued all the same, so it plays again. */
static void chain_next(void) {
    if (!chain_running || !app.chain.on || !app.chain.count || !mk_engine_playing()) {
        chain_running = 0;
        return;
    }
    chain_due += phrase_of(mk_engine_pattern());
    chain_at = (uint8_t)((chain_at + 1) % app.chain.count);
    change_to(app.chain_bank * 16 + app.chain.pattern[chain_at], 0, chain_due ? chain_due : 1);
}

static void start(void) {
    chain_running = app.chain.on && app.chain.count;
    chain_at = 0;
    chain_due = 0;                                      /* the first entry takes over on the first tick */
    if (chain_running) change_to(app.chain_bank * 16 + app.chain.pattern[0], 1, 0);
    program_play(mk_engine_pending() ? mk_engine_pending() : mk_engine_pattern());     /* before MIDI Start */
    mk_engine_start();
    mk_arp_sync();                                      /* arp steps fall on the tracks' steps */
}

/* Following a clock, Play waits for its next pulse, which is the first tick. */
void app_start(void) {
    uint32_t state = app_lock();
    int following = source != MK_SYNC_INTERNAL;
    if (following) {
        mk_clock_arm();
        mk_clock_hold(1);
    }
    app_unlock(state);
    start();
    state = app_lock();
    if (following) mk_clock_hold(0);
    app_unlock(state);
}

/* Record then Play: a bar of four beats on the Play light and the display, then the pattern
 * starts. Following a clock there is no bar to count: it starts as Play does. */
void app_count_in(void) {
    if (source != MK_SYNC_INTERNAL) {
        app_start();
        return;
    }
    chain_running = 0;
    uint32_t state = app_lock();
    ticks = 0;
    count_in = 4 * MK_PPQN;
    app_unlock(state);
}

int app_counting(void) { return (count_in + MK_PPQN - 1) / MK_PPQN; }

/* Stop lets a waiting pattern take over; the chain's next entry is not wanted then. */
void app_stop(void) {
    uint32_t state = app_lock();
    count_in = 0;
    if (chain_running && mk_engine_pending()) {
        mk_engine_switch(NULL, 0);
        app.pending_slot = NO_SLOT;
    }
    app_unlock(state);
    chain_running = 0;
    mk_engine_stop();
}

void app_save(int slot) {
    uint32_t state = app_lock();
    memcpy(SCRATCH, mk_engine_pattern(), sizeof *SCRATCH);
    app_unlock(state);
    int result = mk_store_save(slot, SCRATCH);
    if (result == MK_STORE_OK) {
        app.slot = (uint8_t)slot;
        app.settings.slot = app.slot;
        app.settings_dirty = 1;
        app.dirty = 0;
        mutated = 0;                                    /* what was saved is the pattern now */
    }
    app_message(result == MK_STORE_OK ? "Pattern Saved" : result == MK_STORE_FULL ? "Memory Full" : "Save Failed");
}

void app_reload(void) {
    load_or_new(app.slot, SCRATCH, mk_engine_pattern());
    uint32_t state = app_lock();
    memcpy(mk_engine_pattern(), SCRATCH, sizeof *SCRATCH);
    app_unlock(state);
    program_loaded(mk_engine_pattern());
    for (int t = 0; t < MK_TRACKS; t++) mk_engine_edited(t);
    app.dirty = 0;
    undo_track = 0xFF;
    mutated = 0;
    app_message("Pattern Reloaded");
}

static uint8_t group_kind = 0xFF, group_track;
static uint32_t group_at;

void app_snapshot(void) {
    uint32_t state = app_lock();
    memcpy(&undo, &mk_engine_pattern()->track[app.track], sizeof undo);
    undo_track = app.track;
    app_unlock(state);
    group_kind = 0xFF;
}

/* A run of the same adjustment on the same track - turns, strip moves, repeated key presses less
 * than 1.5 s apart - is one step of Undo: the copy is taken at its first move only. */
void app_snapshot_for(int kind) {
    uint32_t now = ks_millis();
    int same = kind == group_kind && app.track == group_track && now - group_at < 1500;
    if (!same) app_snapshot();
    group_kind = (uint8_t)kind;
    group_track = app.track;
    group_at = now;
}

void app_undo(void) {
    static mk_track swap;
    if (undo_track >= MK_TRACKS) return;
    mk_track *track = &mk_engine_pattern()->track[undo_track];
    uint32_t state = app_lock();
    memcpy(&swap, track, sizeof swap);
    memcpy(track, &undo, sizeof undo);
    memcpy(&undo, &swap, sizeof swap);
    app_unlock(state);
    mk_engine_cancel_queued(undo_track);                /* a length or division waiting goes too */
    mk_engine_set_length(undo_track, track->length);
    mk_engine_edited(undo_track);
    group_kind = 0xFF;
    app.dirty = 1;
    app_message("Undo");
}

/* Mutate, as in the stock firmware: the variation is made when the button is let go, and how
 * long it was held says how far it goes (mk_mutate_amount). Every one is a variation of the
 * track as it was before the first, and the reset brings that back. Let go at amount 0, the
 * variation playing becomes the track. Saving keeps the variation too; loading, reloading or
 * changing pattern forgets there was one. */
void app_mutate_begin(void) {
    const mk_track *track = mutated >> app.track & 1 ? &originals[app.track] : &mk_engine_pattern()->track[app.track];
    if (!mk_track_used(track)) {
        app_message("Track is empty");
        return;
    }
    app.message = 0;
    app.mutate_at = ks_millis() | 1;
    app.redraw = 1;
}

void app_mutate(int amount) {
    static mk_track work;
    mk_track *track = &mk_engine_pattern()->track[app.track];
    if (!amount) {
        if (mutated >> app.track & 1) app_message("Variation Kept");
        mutated &= (uint8_t)~(1 << app.track);
        return;
    }
    uint32_t state = app_lock();
    if (!(mutated >> app.track & 1)) memcpy(&originals[app.track], track, sizeof *track);
    memcpy(&work, track, sizeof work);
    app_unlock(state);
    if (!mk_track_used(&originals[app.track])) return;
    mutated |= (uint8_t)(1 << app.track);
    mk_mutate(&work, &originals[app.track], amount, engine_random);
    state = app_lock();
    memcpy(track->step, work.step, sizeof track->step);
    app_unlock(state);
    mk_engine_edited(app.track);
    app.dirty = 1;
    app_message("Track Mutated");
}

void app_mutate_reset(void) {
    if (!(mutated >> app.track & 1)) return;
    mk_track *track = &mk_engine_pattern()->track[app.track];
    uint32_t state = app_lock();
    memcpy(track->step, originals[app.track].step, sizeof track->step);
    app_unlock(state);
    mutated &= (uint8_t)~(1 << app.track);
    mk_engine_edited(app.track);
    app_message("Mutate Reset");
}

int app_mutated(void) { return mutated >> app.track & 1; }

/* ---- start ---- */

static void splash(void) {
    app.layer = 0xFF;                                   /* screens.c draws the name for this */
    screens_draw();
    for (int led = KS_LED_OCT_DOWN; led <= KS_LED_ENCODER; led++) {
        ks_led(led, 0x00303030);
        ks_leds_show();
        ks_delay_ms(60);
        ks_led(led, 0);
    }
    ks_leds_show();
    ks_delay_ms(250);
    app.layer = LAYER_HOME;
}

int main(void) {
    ks_init();
    mk_store_init();
    app.settings = (mk_settings){ .version = MK_SETTINGS_VERSION, .keys_on_track = 1, .seq_on = 1, .brightness = 0x8D,
                                   .arp = { .mode = MK_ARP_UP, .octaves = 1, .division = MK_DIV_16, .gate = 50, .swing = 50, .length = 16 },
                                   .cv = { .pitch_ref = 3, .gate_retrig = MK_RETRIG_LEGATO, .gate_format = 1,
                                           .mod_source = { MK_MOD_VELOCITY, MK_MOD_WHEEL }, .mod_volts = { 5, 5 }, .bend_range = 2,
                                           .vibrato_rate = 10 } };
    mk_settings stored;
    if (mk_store_load_settings(&stored) == MK_STORE_OK && stored.version == MK_SETTINGS_VERSION) app.settings = stored;
    app.slot = app.settings.slot < MK_SLOTS ? app.settings.slot : 0;
    app.pending_slot = NO_SLOT;
    app.channel_target = -1;
    load_or_new(app.slot, &buffers[0], NULL);
    chain_load(app.slot / 16);
    mk_engine_init(&buffers[0], &io);
    program_loaded(&buffers[0]);
    mk_engine_enable(app.settings.seq_on);
    mk_arp_init(&app.settings.arp, &arp_io);
    mk_clock_init(&clock_io);
    cv_apply();
    ui_chord_changed(1);
    splash();
    ks_timer_start(5208, tick);
    app.redraw = 1;

    uint32_t last_draw = 0;
    for (;;) {
        ui_poll();
        controls_poll(ks_millis());
        cv_poll(ks_millis());
        sync_poll();
        thru_poll(&din_in, KS_MIDI_DIN);
        thru_poll(&usb_in, KS_MIDI_USB);
        if (switched) {                                 /* the pattern chosen earlier has taken over */
            switched = 0;
            app.slot = app.pending_slot < MK_SLOTS ? app.pending_slot : app.slot;
            app.pending_slot = NO_SLOT;
            app.settings.slot = app.slot;
            app.settings_dirty = 1;
            app.dirty = 0;
            undo_track = 0xFF;
            mutated = 0;
            app.redraw = 1;
            chain_next();
        }
        if (app.pending_slot != NO_SLOT && !mk_engine_pending() && !switched) {     /* it took over at once */
            switched = 1;
            continue;
        }
        uint32_t now = ks_millis();
        if (app.message && (int32_t)(now - app.message_until) >= 0) {
            app.message = 0;
            app.redraw = 1;
        }
        if (app.settings_dirty == 1) {                  /* written a moment later, and only while stopped */
            app.settings_dirty = 2;
            settings_changed_at = now;
        }
        if (app.settings_dirty == 2 && !mk_engine_playing() && now - settings_changed_at > 2000) {
            mk_store_save_settings(&app.settings);
            app.settings_dirty = 0;
        }
        if (app.slot / 16 != app.chain_bank) chain_load(app.slot / 16);
        if (app.chain_dirty && !mk_engine_playing() && pages_active() != PAGE_CHAIN) app_chain_save();
        if (app.mutate_at && !(ks_buttons() & KS_BTN_MUTATE)) {
            app_mutate(mk_mutate_amount(now - app.mutate_at));
            app.mutate_at = 0;
        }
        if (app.redraw || ((mk_engine_playing() || app_counting() || app.mutate_at) && now - last_draw >= 40)) {
            app.redraw = 0;
            last_draw = now;
            lights_update(ks_buttons());
            screens_draw();
        }
    }
}
