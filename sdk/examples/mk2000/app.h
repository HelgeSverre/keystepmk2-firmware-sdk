/* KeyStep MK2000: the state shared by main.c, ui.c and screens.c. */
#ifndef APP_H
#define APP_H
#include "keystep.h"
#include "mk.h"

enum { REC_OFF, REC_STEP, REC_LIVE };
enum { LAYER_HOME, LAYER_SHIFT, LAYER_CHANNEL, LAYER_TRACKS, LAYER_LENGTH, LAYER_SAVE, LAYER_ARP, LAYER_CHORD };
enum { PAGE_NONE, PAGE_STEPS, PAGE_TRACK, PAGE_GLOBAL, PAGE_CHAIN, PAGE_ARP, PAGE_CHORD, PAGE_SCALE, PAGE_CV };
enum { PAGE_KEY_PLAYS, PAGE_KEY_USED, PAGE_KEY_TRACK };     /* what pages_key did with a key */
#define NO_SLOT 0xFF
#define FIRST_NUMBERED 4        /* keys 4-19 carry the numbers 1-16 */
#define FIRST_EDIT 20
#define KEY_CLEAR 30

typedef struct {
    mk_settings settings;
    uint8_t track;              /* the selected track */
    uint8_t slot;               /* the pattern in use */
    uint8_t pending_slot;       /* the one waiting to take over, or NO_SLOT */
    uint8_t dirty;              /* edits not saved */
    uint8_t settings_dirty;
    uint8_t layer;
    uint8_t recording;
    uint8_t rec_cursor;         /* step recording: the step being written */
    uint8_t transpose_hold;
    uint8_t latch;              /* Hold: the arp's notes, or the played ones, stay after release */
    uint8_t solo;               /* tracks soloed right now, one bit each */
    int8_t channel_target;      /* channel layer: a track picked with a bank key, or -1 */
    uint8_t save_slot;          /* save page: where to */
    int8_t octave;
    uint8_t redraw;
    const char *message;        /* an overlay's value, shown instead of the overview until message_until */
    uint32_t message_until;
    char overlay_title[16];     /* its title line, or empty */
    char overlay_value[20];
    uint8_t overlay_queued;     /* the change waits for the end of a pass: NEXT LOOP */
    uint32_t mutate_at;         /* when Mutate went down, while it is held and a variation is to come; else 0 */
    mk_chain chain;             /* the chain of bank chain_bank, the bank in use */
    uint8_t chain_bank;
    uint8_t chain_dirty;        /* changed since it was last saved */
    uint8_t learning;           /* Chord held: keys played into the user chord so far */
} app_state;

extern app_state app;

/* main.c */
uint32_t app_lock(void);                        /* interrupts off; returns what to pass to app_unlock */
void app_unlock(uint32_t state);
void app_note(uint8_t channel, uint8_t note, uint8_t velocity);     /* velocity 0 = off */
void app_send(const uint8_t *bytes, int n);     /* a whole MIDI message, to DIN and USB */
uint8_t app_keys_channel(void);                 /* where the keys go right now */
int app_scale(int *root);                       /* the scale in force (a MK_SCALE_ or MK_SCALE_USER(notes)) and its root */
uint32_t app_random(void);
int app_take_arp_note(uint8_t *note, uint8_t *velocity);
uint32_t app_arp_until(uint32_t tick);          /* Arp To Seq: set the tick the arp stops at (UINT32_MAX clears, 0 reads) */   /* a note the arp played during a take, 1 if one was waiting */
void app_message(const char *text);             /* an overlay of just this text, for 1.2 s */
void app_overlay(const char *title, const char *value, int queued);     /* again within 1.2 s: it stays */
void app_select_slot(int slot);                 /* by hand: load it, hand it to the engine, chain off */
void app_start(void);                           /* Play: from the top, on the chain's first pattern if it is on */
void app_stop(void);
void app_count_in(void);                        /* a bar, then start */
int app_counting(void);                         /* beats of the count-in left, 4 to 1; 0 when not counting */
void app_chain_save(void);
void app_save(int slot);
void app_reload(void);
void app_snapshot(void);                        /* remember the selected track for Undo */
enum { UNDO_LENGTH, UNDO_DIVISION, UNDO_SHIFT, UNDO_GATE, UNDO_SPICE };
void app_snapshot_for(int kind);                /* the same, once per run of one adjustment (UNDO_) */
void app_undo(void);
void app_mutate_begin(void);                    /* Mutate went down: the helix until it is let go, then the variation */
void app_mutate(int amount);                    /* the selected track: a new variation of what it was, 1 to 100; 0 keeps the one playing as the track */
void app_mutate_reset(void);                    /* and back to that */
int app_mutated(void);                          /* 1 while the selected track is a variation */
uint32_t app_beat_phase(void);                  /* ticks into the current quarter note, 0 to 95 */
int app_external_tempo(void);                   /* tenths of a BPM of the clock followed; 0 not heard, -1 own clock */

/* calib.c: the unit's own calibration of the three CV outputs, from the stock file system */
typedef struct { int32_t low[3], high[3]; } app_calibration;      /* pitch, mod 1, mod 2: what 0 and 65535 become */
int calib_read(app_calibration *out);           /* a bit per output found; the others are left as 0 and 65535 */
int32_t calib_apply(const app_calibration *c, int which, int32_t value);        /* a 16-bit value, corrected */

/* cv.c: what plays on track 1's channel also plays on the CV outputs */
void cv_note(uint8_t note, uint8_t velocity);   /* velocity 0 = off */
void cv_stop(void);                             /* gate down, whatever is held */
void cv_source(int source, int value);          /* MK_MOD_AFTERTOUCH or MK_MOD_WHEEL moved: 0 to 127 */
void cv_bend(int bend14);
void cv_apply(void);                            /* after a change to app.settings.cv */
int cv_calibrated(void);                        /* a bit per output with a calibration: pitch, mod 1, mod 2 */
void cv_poll(uint32_t now);

/* controls.c */
void controls_poll(uint32_t now);               /* the strips, aftertouch and the pedal */
const char *controls_text(void);                /* "Gate 45 %" while Shift + a strip is in use, or NULL */

/* record.c: live recording, a take at a time; see there */
enum { TAKE_NONE, TAKE_ARMED, TAKE_ON, TAKE_FINISHING };
void record_live_start(void);                   /* Record while playing (or counting in): arm the selected track */
void record_live_press(void);                   /* Record again: end the take, on a bar if it is free length */
int record_live_note(const uint8_t *notes, int n, uint8_t velocity);    /* 1 if the take used them */
void record_live_track_changed(void);           /* after app.track changed */
void record_live_stop(void);                    /* the transport stopped */
void record_live_poll(void);
int record_phase(void);                         /* TAKE_ of the take the keys go to */
int record_track(void);
int record_closing(void);                       /* a track whose take ends at the next bar, or -1 */
int record_free_steps(int track);               /* steps of a free take so far; 0 if none */

/* ui.c */
void ui_poll(void);
void ui_chord_changed(int voicing_too);          /* after a change to app.settings.chord, and once at start-up */
void ui_quantize(int percent);                  /* the selected track: 100, or 50 for half way */
void ui_combo_used(void);                       /* a held button was used with something: its tap does nothing */

/* pages.c: the pages that stay open until Back. While the buttons that opened one are still
 * held it has every control; after that a held layer takes over while it is held. */
void pages_open(int kind, uint32_t buttons);
void pages_close(void);
int pages_active(void);                         /* PAGE_ */
void pages_buttons(uint32_t buttons);           /* every poll: notes which opening buttons were let go */
int pages_holding(void);                        /* the buttons that opened the page are still down */
int pages_key(int key, uint8_t note, uint8_t velocity, int shift, int seq);     /* PAGE_KEY_; shift, seq: held */
void pages_key_up(int key);
int pages_hold(void);                           /* the Hold button; 1 if the page used it */
int pages_clear(void);                          /* Shift + Clear; 1 if the page used it */
void pages_turn(int by);
void pages_click(void);
void pages_back(void);
int pages_draw(void);                           /* 1 if a page was drawn */

/* screens.c */
void screens_draw(void);
void helix_draw(uint32_t pressed_at, uint32_t now);     /* helix.c: the picture while Mutate is held */
void lights_update(uint32_t buttons);

/* screens.c: the pieces the screens are drawn from, shared with pages.c. Rows: small font at 0,
 * large font at 7 (its capitals start three rows down), small font at 22, a bar at 30. */
#define TOP 0
#define MID 7
#define LOW 22
extern const ks_font *const small_font, *const large_font;
extern const ks_font tiny_font;                 /* tinyfont.c: 3 x 5 capitals and digits */
char *put(char *at, const char *text);          /* no printf: text is built with these */
char *put_number(char *at, int value);
char *note_name(char *at, int note);
int text(const ks_font *font, int x, int y, const char *s);        /* returns the x after it */
void right(const ks_font *font, int y, const char *s);
int boxed(const ks_font *font, int x, int y, const char *s);       /* dark on a filled box */
void cells(int used, int cursor);               /* sixteen cells along the bottom, one bit each */
/* program.c: each track's program and bank select */
void program_loaded(const mk_pattern *p);       /* the pattern now playing: send what changed */
void program_play(const mk_pattern *p);         /* Play from stopped: the tracks set to Load + Play */
void program_edited(mk_pattern *p, int track);  /* channel, program or bank edited: hold or free, and send */
void program_resolve(mk_pattern *p);            /* after loading: fix the holds */
int program_holder(const mk_pattern *p, int track);     /* the track holding `track` back, or -1 */
char *length_text(char *at, int length, int division);     /* "3 bars", "1 bar", "2 bars + 4", "4 steps" */
char *steps_text(char *at, int steps);                      /* "48 steps", "1 step" */
int steps_in_bar(int division);                             /* 16 at 1/16; 0 when a bar is no whole number of steps */

#endif
