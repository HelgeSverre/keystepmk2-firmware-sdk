/* KeyStep MK2000: the display and the button lights. The rows are in app.h. */
#include "app.h"
#include "keystep_fonts.h"

#define SMALL (&ks_font_small)
#define LARGE (&ks_font_large)

const ks_font *const small_font = SMALL, *const large_font = LARGE;   /* the fonts live here only */

/* ---- text building, since there is no printf ---- */

char *put(char *at, const char *text) {
    while (*text) *at++ = *text++;
    *at = 0;
    return at;
}

char *put_number(char *at, int value) {
    char digits[12];
    if (value < 0) {
        *at++ = '-';
        value = -value;
    }
    return put(at, ks_utoa((uint32_t)value, digits));
}

int text(const ks_font *font, int x, int y, const char *s) { return ks_oled_text_font(font, x, y, s); }

void right(const ks_font *font, int y, const char *s) { text(font, KS_OLED_W - ks_font_width(font, s), y, s); }

int boxed(const ks_font *font, int x, int y, const char *s) {
    int w = ks_font_width(font, s), top = font == LARGE ? y + 2 : y - 1, h = font == LARGE ? 12 : 9;
    ks_oled_rect(x - 1, top, w + 1, h, 1);
    ks_oled_ink(0);
    text(font, x, y, s);
    ks_oled_ink(1);
    return x + w;
}

void cells(int used, int cursor) {
    for (int i = 0; i < 16; i++) {
        int x = i * 8;
        ks_oled_rect(x + 1, 24, 6, 5, 1);
        if (i != cursor && !(used & (1 << i))) ks_oled_rect(x + 2, 25, 4, 3, 0);
        if (i == cursor) ks_oled_rect(x + 1, 30, 6, 1, 1);
    }
}

char *note_name(char *at, int note) {
    static const char names[] = "C C#D D#E F F#G G#A A#B ";
    *at++ = names[note % 12 * 2];
    if (names[note % 12 * 2 + 1] == '#') *at++ = '#';
    return put_number(at, note / 12 - 1);
}

/* ---- pieces ---- */

/* The four tracks: the selected one in a box, muted struck through, empty as dashes. With Seq
 * off no track plays whatever its mute says, so the line says that instead. */
static void track_line(const char *at_right) {
    const mk_pattern *p = mk_engine_pattern();
    int x = 1;
    right(SMALL, LOW, at_right);
    if (!app.settings.seq_on) {
        text(SMALL, 0, LOW, "Seq off");
        return;
    }
    for (int t = 0; t < MK_TRACKS; t++) {
        char name[3] = { 'T', (char)('1' + t), 0 };
        const char *shown = mk_track_used(&p->track[t]) || t == app.track ? name : "--";
        int end = t == app.track ? boxed(SMALL, x, LOW, shown) : text(SMALL, x, LOW, shown);
        int silent = p->track[t].muted || (app.solo && !(app.solo & (1 << t)));
        if (silent) ks_oled_rect(x - 1, LOW + 3, end - x + 1, 1, t != app.track);
        x = end + 5;
    }
}

static void preset_text(char *at, int slot) {
    at = put_number(put(at, "Bank: "), slot / 16 + 1);
    put_number(put(at, " | Preset: "), slot % 16 + 1);
}

/* ---- screens ---- */

/* ---- the four-track overview, the page under everything else ---- */

#define TINY (&tiny_font)
#define LANE_TOP 9              /* four lanes of 5 rows, a row apart, under the header */
#define STRIP_X 10              /* the activity strip: x 10 to 99 */
#define STRIP_W 90
#define FLAG_X 101
#define LABEL_R 128

static void tiny_right(int right_x, int y, const char *s) { text(TINY, right_x - ks_font_width(TINY, s), y, s); }

/* Header: tempo, pattern (bank-preset, * unsaved, > the one waiting), where the keys go, transport. */
static void overview_header(void) {
    const mk_pattern *p = mk_engine_pattern();
    char line[24], *at;
    int tempo = app_external_tempo();
    at = tempo < 0 ? line : put(line, "Ext ");
    if (tempo < 0) tempo = p->tempo;
    if (tempo) put_number(put(put_number(at, tempo / 10), "."), tempo % 10);
    else put(at, "--");
    int x = text(SMALL, 0, TOP, line) + 4;
    if (!app.settings.seq_on) {
        put(line, "Seq off");
    } else {
        at = put_number(put(put_number(line, app.slot / 16 + 1), "-"), app.slot % 16 + 1);
        if (app.dirty) at = put(at, "*");
        if (app.pending_slot != NO_SLOT) put_number(put(put_number(put(at, ">"), app.pending_slot / 16 + 1), "-"), app.pending_slot % 16 + 1);
    }
    int end = text(SMALL, x, TOP, line);
    at = put(line, "Kbd ");                             /* the keyboard's destination, not the selection */
    if (app.settings.keys_on_track || app.recording) put_number(put(at, "T"), app.track + 1);
    else put_number(at, app.settings.home_channel + 1);
    int kbd = LABEL_R - 8 - ks_font_width(SMALL, line);
    text(SMALL, kbd, TOP, line);
    int root, scale = app_scale(&root);                 /* the scale the keys are held to, where there is room */
    if (scale) {
        put(put(put(line, mk_root_name[root]), " "), scale & 0x1000 ? "Usr" : mk_scale_short[scale]);
        if (end + 4 + ks_font_width(SMALL, line) <= kbd - 2) text(SMALL, end + 4, TOP, line);
    }
    if (mk_engine_playing())                            /* a triangle while playing, a square when stopped */
        for (int c = 0; c < 4; c++) ks_oled_rect(123 + c, 1 + c, 1, 7 - 2 * c, 1);
    else
        ks_oled_rect(123, 2, 5, 5, 1);
}

/* One track's lane: number (boxed when selected; K after it when the keys play it), the steps that
 * have notes along the strip with the playhead as a full-height line, a flag and the length. */
static void overview_lane(int t) {
    const mk_pattern *p = mk_engine_pattern();
    const mk_track *tr = &p->track[t];
    int y = LANE_TOP + 6 * t, playing = mk_engine_playing();
    char label[8] = { (char)('1' + t), 0 };
    if (t == app.track) {
        ks_oled_rect(0, y, 5, 5, 1);
        ks_oled_ink(0);
        text(TINY, 1, y, label);
        ks_oled_ink(1);
    } else {
        text(TINY, 1, y, label);
    }
    if ((app.settings.keys_on_track || app.recording) && t == app.track) text(TINY, 6, y, "K");

    int free_steps = record_free_steps(t);
    int length = free_steps ? free_steps : tr->length, used = mk_track_used(tr) || free_steps;
    int silent = tr->muted || (app.solo && !(app.solo & (1 << t))) || !app.settings.seq_on;
    int ticks = mk_div_ticks[tr->division < MK_DIV_COUNT ? tr->division : MK_DIV_16];
    if (STRIP_W / length >= 3) {                        /* room for a cell per step, a pixel apart */
        for (int s = 0; s < length; s++) {
            int x = STRIP_X + s * STRIP_W / length, w = (s + 1) * STRIP_W / length - s * STRIP_W / length - 1;
            if (!mk_step_used(&tr->step[s])) ks_oled_pixel(x + w / 2, y + 2, 1);
            else if (!silent) ks_oled_rect(x, y + 1, w, 3, 1);
            else {                                      /* muted or soloed out: hollow */
                ks_oled_rect(x, y + 1, w, 1, 1);
                ks_oled_rect(x, y + 3, w, 1, 1);
            }
            if (s && (uint32_t)s * ticks % MK_BAR == 0) ks_oled_pixel(x - 1, y + 4, 1);   /* bar lines */
        }
    } else {                                            /* a pixel covers one step or more */
        for (int i = 0; i < STRIP_W; i++) {
            int from = i * length / STRIP_W, to = (i + 1) * length / STRIP_W;
            if (to <= from) to = from + 1;
            int note = 0, bar = 0;
            for (int s = from; s < to; s++) {
                note |= mk_step_used(&tr->step[s]);
                bar |= s && (uint32_t)s * ticks % MK_BAR == 0;
            }
            int x = STRIP_X + i;
            if (note && !silent) ks_oled_rect(x, y + 1, 1, 3, 1);
            else if (note) {
                ks_oled_pixel(x, y + 1, 1);
                ks_oled_pixel(x, y + 3, 1);
            } else if (!used ? i % 4 == 0 : i % 2 == 0) ks_oled_pixel(x, y + 2, 1);
            if (bar) ks_oled_pixel(x, y + 4, 1);
        }
    }
    if (playing && used && !mk_engine_restart_waiting(t)) {
        int at = mk_engine_position(t) * 256 + mk_engine_step_phase(t);
        int x = STRIP_X + (int)((uint32_t)at * STRIP_W / ((uint32_t)length * 256));
        if (x >= STRIP_X + STRIP_W) x = STRIP_X + STRIP_W - 1;
        ks_oled_rect(x, y, 1, 5, 1);
    }

    /* flag: R recording (blinks on the beat while armed, quickly while ending), M muted, S soloed */
    int phase = record_track() == t ? record_phase() : record_closing() == t ? TAKE_FINISHING : TAKE_NONE;
    int beat = app_beat_phase() < MK_PPQN / 2, fast = (ks_millis() / 100) & 1;
    const char *flag = phase == TAKE_ARMED ? (beat ? "R" : "") : phase == TAKE_FINISHING ? (fast ? "R" : "")
                     : phase == TAKE_ON ? "R" : tr->muted ? "M" : app.solo & (1 << t) ? "S" : "";
    if (phase == TAKE_ON) {
        ks_oled_rect(FLAG_X - 1, y, 5, 5, 1);
        ks_oled_ink(0);
        text(TINY, FLAG_X, y, flag);
        ks_oled_ink(1);
    } else {
        text(TINY, FLAG_X, y, flag);
    }

    /* length: bars and steps over ("2B", "2B+4"), steps under a bar; ">" before a change waiting
     * for the pass. Too wide for the room after the flag: the steps alone. */
    int queued = mk_engine_queued_length(t), division = mk_engine_queued_division(t);
    if (!used && !queued) {
        tiny_right(LABEL_R, y, "-");
        return;
    }
    int shown = queued ? queued : length, shown_ticks = mk_div_ticks[division >= 0 ? division : tr->division < MK_DIV_COUNT ? tr->division : MK_DIV_16];
    int per_bar = MK_BAR % shown_ticks ? 0 : MK_BAR / shown_ticks;
    char *start = queued || division >= 0 ? put(label, ">") : label, *at = start;
    if (per_bar && shown >= per_bar) {
        at = put(put_number(at, shown / per_bar), "B");
        if (shown % per_bar) put_number(put(at, "+"), shown % per_bar);
    } else {
        put_number(at, shown);
    }
    if (ks_font_width(TINY, label) > LABEL_R - FLAG_X - 5) put_number(start, shown);
    tiny_right(LABEL_R, y, label);
}

/* Messages and changes made with a gesture: a title, the value large, and NEXT LOOP boxed when
 * the change waits for the end of a pass. Drawn instead of the overview for app_message's time. */
static void overlay(void) {
    if (app.overlay_title[0]) text(SMALL, 0, TOP, app.overlay_title);
    text(LARGE, 0, MID, app.message);
    if (app.overlay_queued) boxed(SMALL, 1, LOW, "NEXT LOOP");
}

static void home(void) {
    if (app.message) {
        overlay();
        return;
    }
    if (controls_text()) {                              /* Shift + a strip: the track's gate or Spice */
        char line[16];
        put(put_number(put(line, "T"), app.track + 1), " Track");
        text(SMALL, 0, TOP, line);
        text(LARGE, 0, MID, controls_text());
        return;
    }
    overview_header();
    for (int t = 0; t < MK_TRACKS; t++) overview_lane(t);
}

static void channel_screen(uint32_t buttons) {
    const mk_pattern *p = mk_engine_pattern();
    int target = app.channel_target >= 0 ? app.channel_target : buttons & KS_BTN_SEQ ? app.track : -1;
    int shown = target >= 0 ? target : app.track;
    char kbd[12], trk[16], line[40], *at;
    text(SMALL, 0, TOP, "MIDI Channel");
    right(SMALL, TOP, "hold + key");
    at = put(kbd, app.settings.keys_on_track ? "Kbd T" : "Kbd ");
    put_number(at, app.settings.keys_on_track ? app.track + 1 : app.settings.home_channel + 1);
    at = put_number(put(trk, "T"), shown + 1);
    put_number(put(at, " > "), p->track[shown].channel + 1);
    if (target < 0) {
        boxed(LARGE, 1, MID, kbd);
        right(LARGE, MID, trk);
    } else {
        text(LARGE, 1, MID, kbd);
        boxed(LARGE, KS_OLED_W - ks_font_width(LARGE, trk) - 1, MID, trk);
    }
    at = line;
    for (int t = 0; t < MK_TRACKS; t++) {
        at = put_number(put(at, "T"), t + 1);
        at = put_number(put(at, ":"), p->track[t].channel + 1);
        at = put(at, "  ");
    }
    text(SMALL, 0, LOW, line);
}

static void tracks_screen(void) {
    const mk_track *t = &mk_engine_pattern()->track[app.track];
    char big[16], small[12];
    text(SMALL, 0, TOP, "Tracks");
    right(SMALL, TOP, "hold + key");
    put_number(put(big, "Track "), app.track + 1);
    text(LARGE, 0, MID, big);
    put_number(put(big, "Ch "), t->channel + 1);
    right(LARGE, MID, big);
    put(put_number(small, t->length), " st");
    track_line(small);
}

/* Steps in a bar at a time division; 0 when a bar is not a whole number of steps (dotted). */
int steps_in_bar(int division) {
    int ticks = mk_div_ticks[division >= 0 && division < MK_DIV_COUNT ? division : MK_DIV_16];
    return MK_BAR % ticks ? 0 : MK_BAR / ticks;
}

char *steps_text(char *at, int steps) { return put(put_number(at, steps), steps == 1 ? " step" : " steps"); }

/* "3 bars", "1 bar", "2 bars + 4" (bars and steps over), or "4 steps" when under a bar or when
 * a bar is no whole number of steps. */
char *length_text(char *at, int length, int division) {
    int per_bar = steps_in_bar(division);
    if (!per_bar || length < per_bar) return steps_text(at, length);
    int bars = length / per_bar, rest = length % per_bar;
    at = put(put_number(at, bars), bars == 1 ? " bar" : " bars");
    return rest ? put_number(put(at, " + "), rest) : at;
}

/* The length as a ruler along the bottom rows: a pixel a step (128 steps fill the width), a gap
 * and a tick at each bar line. Solid as far as both lengths reach; between the two (a length
 * waiting for the loop) only its outline. Past them, a short tick at each bar line. */
static void ruler(int now, int next, int per_bar) {
    int solid = now < next ? now : next, reach = now < next ? next : now;
    for (int x = 0; x < KS_OLED_W; x++) {
        int edge = per_bar && x > 0 && x % per_bar == 0;
        if (x < solid) {
            if (!edge) ks_oled_rect(x, 25, 1, 5, 1);
        } else if (x < reach) {
            if (!edge) {
                ks_oled_rect(x, 25, 1, 1, 1);
                ks_oled_rect(x, 29, 1, 1, 1);
            }
        } else if (edge) {
            ks_oled_rect(x, 27, 1, 3, 1);
        }
        if (edge) ks_oled_rect(x, 31, 1, 1, 1);
    }
}

/* Shift + Tempo: numbered key n is n bars, the encoder a step. Bars large, the steps at the top
 * right, a ruler of the steps along the bottom. A change while playing waits for the end of the
 * track's loop: both lengths, "next loop", and the ruler's outline to the new length. */
static void length_screen(void) {
    const mk_track *t = &mk_engine_pattern()->track[app.track];
    int queued = mk_engine_queued_length(app.track), queued_division = mk_engine_queued_division(app.track);
    int division = queued_division >= 0 ? queued_division : t->division;
    int length = queued ? queued : t->length, changing = queued && queued != t->length;
    int per_bar = steps_in_bar(division), waiting = queued || queued_division >= 0;
    char line[32], *at;
    put(put_number(put(line, "T"), app.track + 1), " Length");
    text(SMALL, 0, TOP, line);

    at = changing ? put(put_number(line, t->length), " > ") : line;
    steps_text(at, length);
    if (!waiting && per_bar && length < per_bar) put(put_number(line, per_bar), " a bar");     /* the big line has the steps */
    right(SMALL, TOP, line);

    int old_bar = steps_in_bar(t->division), room = KS_OLED_W - (waiting ? ks_font_width(SMALL, "next loop") + 4 : 0);
    length_text(line, length, division);
    char both[32];
    both[0] = 0;
    if (changing && per_bar && old_bar && t->length % old_bar == 0 && length % per_bar == 0) {
        int bars = length / per_bar;                    /* whole bars both: "1 > 2 bars" */
        put(put_number(put(put_number(both, t->length / old_bar), " > "), bars), bars == 1 ? " bar" : " bars");
    }
    text(LARGE, 0, MID, both[0] && ks_font_width(LARGE, both) <= room ? both : line);
    if (waiting) right(SMALL, 11, "next loop");
    ruler(t->length, length, per_bar);
}

static void slots_screen(void) {
    int bank = app.slot / 16, used = 0;
    char line[32];
    for (int i = 0; i < 16; i++) used |= mk_store_has(bank * 16 + i) << i;
    put_number(put(line, "Bank "), bank + 1);
    text(SMALL, 0, TOP, line);
    right(SMALL, TOP, "hold + key");
    if (app.message) {
        text(LARGE, 0, MID, app.message);
    } else if (controls_text()) {                       /* Shift + a strip: the track's gate or Spice */
        put(put_number(put(line, "T"), app.track + 1), " ");
        int x = text(LARGE, 0, MID, line);
        text(LARGE, x, MID, controls_text());
    } else {
        char *at = put_number(put(line, "Preset "), app.slot % 16 + 1);
        if (app.pending_slot != NO_SLOT) put_number(put(at, " > "), app.pending_slot % 16 + 1);
        else if (app.dirty) put(at, "*");
        text(LARGE, 0, MID, line);
    }
    cells(used, app.slot % 16);
}

static void save_screen(void) {
    char line[32];
    text(SMALL, 0, TOP, "Save Pattern");
    right(SMALL, TOP, "click: save");
    preset_text(line, app.save_slot);
    text(LARGE, 0, MID, line);
    text(SMALL, 0, LOW, mk_store_has(app.save_slot) ? "Replaces a pattern" : "Empty slot");
    right(SMALL, LOW, "Back");
}

static void step_record_screen(void) {
    const mk_track *t = &mk_engine_pattern()->track[app.track];
    const mk_step *step = &t->step[app.rec_cursor];
    char line[40], *at;
    int page = app.rec_cursor / 16, used = 0;
    put(put_number(put(line, "T"), app.track + 1), app.settings.overdub ? " Overdub" : " Rec");
    text(SMALL, 0, TOP, line);
    put_number(put(line, "Step "), app.rec_cursor + 1);
    right(SMALL, TOP, line);
    at = line;
    *at = 0;
    for (int i = 0; i < MK_POLY && step->note[i] && at - line < 28; i++) at = put(note_name(at, step->note[i]), " ");
    text(LARGE, 0, MID, line[0] ? line : app.rec_cursor ? "" : "Keys: add notes");
    for (int i = 0; i < 16 && page * 16 + i < t->length; i++) used |= mk_step_used(&t->step[page * 16 + i]) << i;
    cells(used, app.rec_cursor % 16);
}

static void splash(void) {
    text(SMALL, 0, TOP, "Unofficial");
    right(SMALL, TOP, ks_version);
    text(LARGE, (KS_OLED_W - ks_font_width(LARGE, "KeyStep MK2000")) / 2, MID + 2, "KeyStep MK2000");
}

static void arp_screen(void) {
    const mk_arp_settings *arp = &app.settings.arp;
    char line[24];
    text(SMALL, 0, TOP, "Arp");
    right(SMALL, TOP, "hold + key");
    text(LARGE, 0, MID, mk_arp_mode_name[arp->mode < MK_ARP_MODES ? arp->mode : 0]);
    put(put_number(line, arp->octaves), " oct");
    right(LARGE, MID, line);
    put(put_number(put(line, "Gate "), arp->gate), " %");     /* Arp + Bend strip */
    text(SMALL, 0, LOW, line);
    right(SMALL, LOW, mk_div_name[arp->division < MK_DIV_COUNT ? arp->division : MK_DIV_16]);   /* Arp + Time Div keys */
}

/* Chord held: the preset, or the keys played so far into the user chord. */
static void chord_screen(void) {
    const mk_chord_settings *chord = &app.settings.chord;
    char line[24];
    text(SMALL, 0, TOP, app.learning ? "User Chord" : "Chord");
    right(SMALL, TOP, "hold + key");
    if (app.learning) {
        put(put_number(line, app.learning), app.learning == 1 ? " note" : " notes");
        text(LARGE, 0, MID, line);
    } else {
        text(LARGE, 0, MID, mk_chord_name[chord->preset < MK_CHORD_COUNT ? chord->preset : 0]);
        right(LARGE, MID, chord->on ? "On" : "Off");
    }
    text(SMALL, 0, LOW, "Keys: user chord");
    right(SMALL, LOW, "turn: preset");
}

static void count_in_screen(void) {
    char line[16];
    put(put_number(put(line, "T"), app.track + 1), " Record");
    text(SMALL, 0, TOP, line);
    put_number(put(line, "Count-in: "), app_counting());
    text(LARGE, 0, MID, line);
    cells((1 << (5 - app_counting())) - 1, 4 - app_counting());
}

void screens_draw(void) {
    uint32_t buttons = ks_buttons();
    ks_oled_clear();
    if (app.mutate_at) {                                /* Mutate still held: the helix, as stock */
        helix_draw(app.mutate_at, ks_millis());
        ks_oled_flush();
        return;
    }
    switch (app.layer) {
    case LAYER_CHANNEL: channel_screen(buttons); break;
    case LAYER_TRACKS: tracks_screen(); break;
    case LAYER_LENGTH: length_screen(); break;
    case LAYER_SHIFT: slots_screen(); break;
    case LAYER_SAVE: save_screen(); break;
    case LAYER_ARP: arp_screen(); break;
    case LAYER_CHORD: chord_screen(); break;
    case LAYER_HOME:
        if (pages_draw()) break;
        if (app_counting()) count_in_screen();
        else if (app.recording == REC_STEP && !app.message) step_record_screen();
        else home();
        break;
    default: splash(); break;
    }
    ks_oled_flush();
}

/* ---- lights ---- */

static uint32_t scale(uint32_t rgb, uint32_t level) {  /* level 0-255 */
    uint32_t r = (rgb >> 16 & 0xFF) * level / 255, g = (rgb >> 8 & 0xFF) * level / 255, b = (rgb & 0xFF) * level / 255;
    return r << 16 | g << 8 | b;
}

/* A colour of the wheel at full strength: 0 red, 120 green, 240 blue. */
static uint32_t hue(uint32_t degrees) {
    uint32_t sector = degrees / 60 % 6, up = degrees % 60 * 255 / 60, down = 255 - up;
    switch (sector) {
    case 0: return 0xFF0000 | up << 8;
    case 1: return down << 16 | 0x00FF00;
    case 2: return 0x00FF00 | up;
    case 3: return down << 8 | 0x0000FF;
    case 4: return up << 16 | 0x0000FF;
    default: return 0xFF0000 | down;
    }
}

void lights_update(uint32_t buttons) {
    static const uint32_t track_colour[MK_TRACKS] = { 0xFF5000, 0x00A0C0, 0xC020A0, 0x30C010 };
    static uint32_t shown[KS_LED_COUNT];
    uint32_t want[KS_LED_COUNT] = { 0 }, bright = app.settings.brightness, dim = bright / 6, white = 0xFFFFFF;
    int counting = app_counting(), playing = mk_engine_playing() || counting, beat = app_beat_phase() < 12;
    int blink = (ks_millis() / 250) & 1;

    want[KS_LED_SEQ] = scale(track_colour[app.track], app.settings.seq_on ? bright : dim);
    want[KS_LED_ARP] = app.settings.arp_on ? scale(white, bright) : 0;
    want[KS_LED_MUTATE] = app.mutate_at ? scale(hue((ks_millis() - app.mutate_at) * 38 / 1000), bright) : app_mutated() ? scale(white, bright) : 0;
    want[KS_LED_CHORD] = app.settings.chord.on ? scale(white, bright) : 0;
    want[KS_LED_PLAY] = playing && beat ? scale(0x00FF20, bright) : playing ? scale(0x00FF20, dim) : 0;
    want[KS_LED_STOP] = playing ? 0 : scale(white, dim);
    int take = record_phase(), fast = (ks_millis() / 100) & 1;     /* armed: on the beat; ending: quick */
    int red = counting || take == TAKE_ARMED ? beat : take == TAKE_FINISHING ? fast : app.recording != REC_OFF;
    want[KS_LED_RECORD] = red ? scale(0xFF0000, bright) : app.settings.overdub && !app.recording ? scale(0xFF0000, dim) : 0;
    want[KS_LED_HOLD] = app.transpose_hold ? (blink ? scale(white, bright) : 0) : app.latch ? scale(white, bright) : 0;
    want[KS_LED_SHIFT] = buttons & KS_BTN_SHIFT ? scale(white, bright) : 0;
    want[KS_LED_TEMPO] = buttons & KS_BTN_TEMPO ? scale(white, bright) : 0;
    want[KS_LED_OCT_UP] = app.octave > 0 ? scale(white, bright * (uint32_t)app.octave / 3) : 0;
    want[KS_LED_OCT_DOWN] = app.octave < 0 ? scale(white, bright * (uint32_t)-app.octave / 3) : 0;
    want[KS_LED_ENCODER] = app.layer == LAYER_SAVE || pages_active() ? scale(white, bright) : 0;

    int changed = 0;
    for (int led = KS_LED_OCT_DOWN; led <= KS_LED_ENCODER; led++) {
        if (want[led] == shown[led]) continue;
        shown[led] = want[led];
        ks_led(led, want[led]);
        changed = 1;
    }
    if (changed) ks_leds_show();                        /* takes 3 ms, so only when something differs */
}
