# KeyStep MK2000 user guide

KeyStep MK2000 is a replacement firmware for the 32-key Arturia KeyStep mk2. It turns the unit
into a four-track step sequencer with an arpeggiator, chords, scales, pattern chains and MIDI
channels you change from the keys. What is printed on the panel keeps its meaning.

This is the plain-text guide; [user-guide.html](user-guide.html) is the same guide as a designed
page with the panel and the displays drawn. How it is built is in [MK2000.md](MK2000.md); how to
put it on a unit and get back to Arturia's firmware is in [FLASHING.md](FLASHING.md).

> MK2000 is unofficial and new. It has run on one unit, over USB MIDI. MIDI on the DIN sockets,
> external clock, MIDI thru and the CV, gate and sync outputs have not been tried on a unit yet.
> Take the copy of your unit's memory that FLASHING.md describes before you install it, and keep
> Arturia's firmware at hand: `just flash-stock` puts it back, and your Arturia patterns are still
> there when you do.

## The panel

Everything you do while playing is a held button plus a key. The keys carry the same printing as
on the stock firmware, and this guide uses these names for them:

| Name | Keys | Used for |
|---|---|---|
| Bank keys 1–4 | the lowest four | Tracks, banks, pages of 16, arp octaves |
| Numbered keys 1–16 | the next sixteen | Patterns, steps, channels, mutes |
| Edit keys | the top twelve | Time division, Nudge, Octave, Double, Quant, Reload, Clear, Undo |

The buttons: **Seq, Arp, Mutate, Chord, Tempo, Record, Stop, Play, Shift, Hold, Oct −, Oct +**,
the **encoder** (turn and click) and **Back**.

A release counts as a **tap** only within a third of a second of the press. Holding a button and
letting go later does nothing by itself, so you can hold Seq to look at the tracks without
switching anything.

## How it is organised

- A **pattern** has four **tracks**, a tempo and a scale choice.
- A **track** has a MIDI channel, a length of 1 to 128 steps (8 bars of 1/16), a time division, swing, gate length
  and direction of its own. Tracks of different lengths and speeds run side by side.
- A **step** holds up to eight notes, with velocity, gate, probability, ratchet, a condition, a
  tie and a timing offset.
- There are 64 pattern slots: 4 **banks** of 16.
- One **arpeggiator** and one **chord** mode work on the keys.
- A new pattern is 120 BPM, with tracks 1–4 on MIDI channels 1–4, each 16 steps of 1/16.
- Everything MK2000 plays goes out on both the MIDI socket and USB.

Three switches decide what happens when you play:

| Light | When lit |
|---|---|
| Seq | The tracks play while the clock runs. Its colour is the selected track: orange, teal, pink, green |
| Arp | The keys go through the arpeggiator |
| Chord | Each key plays a chord |

Play and Stop run the clock. The switches are independent: you can stop the tracks and keep the
arp running in time, or play chords into the arp.

### The home screen

![The home screen: four tracks](previews/overview@4x.png)

The home screen shows all four tracks at once.

- Top line: the tempo (`Ext 121.3` while it follows an outside clock, `Ext --` before the clock
  arrives), the pattern as bank-number (`1-3`; `*` for edits not saved, `>1-4` for a pattern
  waiting to take over), the scale in force when there is room (`D Min`, `D Usr`), `Seq off` when the tracks are switched off, where the keys go (`Kbd T2`:
  the selected track's channel; `Kbd 10`: home channel 10), and a triangle while playing or a
  square while stopped.
- One lane per track. On the left its number, boxed when it is the selected track, and `K` beside
  it when the keys play it. Then its steps, a cell per step (a pixel per step on long tracks),
  with a tick at each bar and a line where it is playing. A muted track's steps are hollow.
- On the right: `R` while it records (blinking on the beat while armed, quickly while finishing),
  `M` muted, `S` soloed; then its length in bars and steps over (`2B`, `2B+4`; under a bar, the
  steps alone: `12`), `>2B` when a new length waits for the end of its loop, `-` for an empty track.

**Overlays.** A change you make with a control (time division, length, Double, arp rate and gate,
Spice, octave, messages such as `Pattern Saved`) shows large over the home screen for about a
second and goes away by itself; turning or pressing again keeps it up. Nothing is waiting on it:
keys, transport and other controls carry on underneath. A change that waits for the end of the
track's loop says `NEXT LOOP` in a box under the value.

![An overlay for a change that waits](previews/overlay@4x.png)

Holding a button that has a layer (Seq, Shift, Shift + Stop, Shift + Tempo, Arp, Chord) shows its
own screen until you let go.

## Your first pattern

1. With the clock stopped, press **Record**. The display shows `T1 Rec` and `Keys: add notes`.
2. Play a note or a chord for each step. **Hold** adds a rest. Keys + **Hold** ties the step into
   the next.
3. Press **Record** again. The track is as long as the steps you entered.
4. Press **Play**.
5. Hold **Seq** and press **bank key 2** to select track 2, and record that the same way. Its
   length can be different.
6. **Shift + Seq**, then click the encoder, to save.

A pattern is saved only when you save it; the `*` on the home screen tells you there is something
to save. Settings and chains are saved by themselves.

## Tracks

| To | Do |
|---|---|
| Select a track | Seq + bank key 1–4. The keys go to it (Track mode) even if they were on Home |
| Mute or unmute track 1–4 | Seq + numbered key 1–4, at once, on Home and on the step page |
| Solo track 1–4 while held | Seq + numbered key 5–8 |
| Open the track's settings | Seq + encoder click |
| Open the track's step page | Seq + encoder turn |
| Set the length | Shift + Tempo, then a numbered key 1–8 for that many bars, or turn for a step at a time |
| Change the time division | Shift + the Time Div edit keys: slower, faster, triplet on or off |
| Move every step one place earlier or later | Shift + Nudge − or Nudge + |
| Move the track an octave | Shift + Octave − or Octave + (up to four octaves either way) |
| Repeat the track after itself | Shift + Double (tracks of up to 64 steps; `Too long to double` past that) |
| Empty the track, keeping its length | Shift + Clear |
| Take back the last edit | Shift + Undo; press again to redo. A run of the same adjustment (Octave, Gate, Spice) within a second and a half is one step |

**Changes while playing wait for the loop.** While the clock runs, a new length or time division
starts when the track next reaches the end of its loop, so it never jumps mid-phrase. Until then
the overlay and the track's lane show it as waiting (`NEXT LOOP`, `>2B`). Stopped, they apply at
once. Mutes, solos and Stop always act at once. A shorter length keeps the steps after it: make
the track long again and they come back.

**The length screen** (Shift + Tempo) shows the length in bars, large (`3 bars`, `2 bars + 4`),
the steps at the top right (`48 steps`), and a ruler along the bottom: a pixel a step, a gap at
each bar line. A length waiting for the loop shows both (`1 > 2 bars`, `16 > 32 steps`), `next
loop`, and the ruler's outline up to the new length. How many steps make a bar depends on the time
division: 16 at 1/16, 8 at 1/8, 24 at 1/16 triplets.

![Shift + Tempo: a length waiting for the loop](previews/length-layer@4x.png)

**Track settings** (Seq + encoder click): Channel, Program, Bank MSB, Bank LSB, Send program,
Length, Time Div, Swing (50–75 %), Gate (10–90 %), Direction (Forward, Reverse, Pendulum, Random),
Follows transpose, Shift (−48 to +48 semitones), Spice, Quantize and Clear automation. Turn to
move, click to edit, turn to change, click or Back to finish.

### Programs and banks

A track can set the program of the synth on its channel: a Virus part in Multi mode, or any synth
that takes Program Change.

| Entry | Values | Sent as |
|---|---|---|
| Program | Off, 1–128 | Program Change 0–127 |
| Bank MSB | Off, 0–127 | CC 0, the value as shown |
| Bank LSB | Off, 0–127 | CC 32, the value as shown |
| Send program | On load, Load + Play | When it goes out |

- The bank bytes go out only with a program, MSB then LSB then the program, back to back, as the
  MIDI specification asks. Leave a bank byte Off when the synth does not use it: the Korg
  minilogue xd takes MSB 0 and LSB 0–4; the Virus classics only CC 32; the OP-1 field neither.
  The synth's manual lists what its banks are numbered.
- **On load**: when the pattern starts playing or is picked (also by a chain, Reload or start-up),
  and when you finish editing the setting, so you hear it. A channel that already has that program
  from MK2000 is not sent again. Play does not send it, so changes you made on the synth survive
  stopping and starting.
- **Load + Play**: also on every Play from stopped, before MIDI Start. The synth goes back to the
  program each time, losing edits made on it.
- A pattern picked while playing sends its programs on the bar where it takes over, right before
  its first notes. Most synths change sound there; some cut what is sounding.
- **Two tracks on one channel** with different programs would fight over one synth. The track you
  just edited onto the clash (its channel or its program) is held: it sends nothing, and its
  Program entry says `held: T1 on ch 3`. It is freed as soon as the clash is gone, by changing its
  channel or program, or the other track's. The same program on both tracks is no clash.
- Many synths ignore Program Change until it is switched on in their own settings (the minilogue
  xd's MIDI Rx Prog Chg, the Moog Muse's Receive Pgm Chng, each Virus part's Prog Change).
- A new pattern from an empty slot takes the programs with the channels.

### MIDI channels

The keys are in one of two states:

- **Track** (to begin with): they play on the selected track's channel.
- **Home**: they play on the home channel (1 to begin with), whatever track is selected.

| To | Do |
|---|---|
| Flip between Track and Home | Tap Shift + Stop |
| Set the home channel (and switch to Home) | Shift + Stop + numbered key, or Shift + Stop + turn |
| Set the selected track's channel | Shift + Stop + Seq + numbered key |
| Set another track's channel | Shift + Stop + bank key, then a numbered key |

While Record is on, the keys always play the selected track.

## Recording

| Start with | You get |
|---|---|
| Record while stopped | **Step recording**: a note or chord per step, Hold for a rest, keys + Hold for a tie. Back or Record ends it |
| Record while playing | **Live recording** into the selected track, as a looper: the take starts at the next bar |
| Record, then Play | A bar of **count-in** on the display and the lights, then a take from the first beat |

Live recording works like a looper, without stopping the music:

1. Select an empty track and press **Record** while playing. The track is **armed**: the Record
   light and its lane's `R` blink on the beat until the next bar, where the take begins (`R`
   steady). A note played up to half a step before the bar counts as the first step.
2. Play. Each note lands on the grid of the track's time division and sounds as you play it.
3. Press **Record** again. The take **finishes** at the next bar (`R` blinks quickly), or at the
   bar just gone if you are less than half a beat late. The track's length becomes the whole bars
   you played and it loops straight away.

- A take with no notes in it changes nothing and says `Nothing recorded`.
- A free take ends by itself at 128 steps.
- **Fixed length:** a track that already has notes, or whose length you set with Shift + Tempo,
  keeps its length. The take still starts on the bar; Record ends it at once.
- Recording **replaces** the track unless Overdub is on (Shift + Record). The track is only
  cleared when you play the first note, so a stray press of Record costs nothing, and Undo brings
  back what was there.
- **Changing track during a take** (Seq + bank key): the take on the old track finishes at the
  next bar and the new track's take starts at that bar. Your notes go to the new track from the
  moment you select it.
- **Stop** ends a take at once; a take with notes keeps them, rounded up to a whole bar.
- Record on Home sends the keys back to the selected track for the take.
- With the arp on, a take records what the arp plays, on the arp's rate, gate and swing. With chord
  mode on, it records the chord. It never records what the tracks themselves play.
- Transpose Hold is out of the way while you record.
- Step recording with Overdub on, over a track that has notes, writes over its steps from step 1
  and keeps its length; turn the encoder to move to another step.
- **Rec Quantize** (global settings, on by default): on, a live note lands on the grid; off, it
  keeps the moment you played it.
- **Quant** (Shift + Quant) puts every step of the track on the grid. Track settings has Quantize
  50 % for half way.
- **Rec Autom** (on by default): the Bend strip, the Mod strip, aftertouch and the pedal are
  recorded into the steps while you record live. Clear automation in track settings takes them off
  again, one kind or all.

## Editing steps

Hold **Seq** and turn the encoder to open the **step page** of the selected track.

```oled
T1 Step 7                past end
C4 E4 G4
[#][ ][#][#]| .  .  # .  .  .  .
```

- **Turn** to move along the steps. You can go on past the end of the track, up to step 128.
- **Press a key** to put its note on the step. Hold several keys for a chord. You hear it on the
  track's channel, and the page stays on the step so you can try another.
- **Hold** (or Shift + Clear) makes the step a rest. Shift + Undo brings back the track as it was
  when you opened the page.
- **Click** opens the step's fields; **Back** returns.
- With **Seq held**: numbered keys 1–8 mute and solo as on Home, numbered keys 9–16 jump to page
  1–8 of 16 steps (the same place in the page), the encoder moves 16 steps at a time, and a bank
  key selects the track.
- On this page the keys enter single notes, fitted to the scale; chord mode and the arp do not
  apply.

**Steps past the end.** A track plays steps 1 to its length. The steps after that keep whatever
you put there and are silent until the length reaches them. They are drawn as dots, or a small
block when they hold a note, with a bar after the last step that plays. Entering a note there
makes the track long enough to play it, to the end of that step's bar; while playing, the new
length waits for the end of the loop like any other.

**A step's fields:**

| Field | Values |
|---|---|
| Velocity | 1–127, for every note of the step |
| Gate | `Track` (the track's gate), then 5–100 % of the step in fives |
| Probability | 0–100 % in fives |
| Ratchet | 1–4 evenly spaced hits |
| Condition | Always, 1 of 2, 2 of 2, 1 of 3, 1 of 4, First, Not first (counted in passes of the track) |
| Tie | The notes run into the next step |
| Offset | −50 to +50 % of a step in fives: early or late |

Keys played while you are inside a step replace its notes.

### Mutate

**Mutate** makes a variation of the selected track when you let go of the button. It moves
stretches of the track up or down the scale, mirrors them, plays them backwards, swaps blocks of
steps, and now and then writes a run. It works out the scale from the notes the track already
has, so the variation stays in key, and it keeps the same number of notes and their velocities.

How long you hold the button says how far it goes. A tap is a moderate variation. Hold it and
the display shows a turning double helix with a line along the bottom: the line is the amount,
growing over a second and shrinking again. Let go when it is short for a small change, long for
a big one.

Each one is a new variation of the original, not of the last one.
**Shift + Mutate** brings the original back. The Mutate light is on while the track is a
variation. Saving keeps the variation as the pattern.

## Patterns

| To | Do |
|---|---|
| Choose a bank | Shift + bank key. This switches to the pattern with the same number in that bank |
| Choose a pattern | Shift + numbered key. While playing it takes over at the next bar, or at once with Pattern change set to At once; stopped, at once. Stop also lets a waiting pattern take over |
| Save | Shift + Seq, then click. A bank key or numbered key, or turning, picks another slot first; Back cancels |
| Reload the saved pattern | Shift + Reload |
| Chain patterns | Shift + Play |

An empty slot gives a new pattern with the tempo and channels of the one you had. The save page
says `Replaces a pattern` or `Empty slot`; `Memory Full` means there is no room left.

**Chains.** Each bank has its own chain. On the chain page, numbered keys add patterns of the
current bank (up to 32), Hold removes the last, Shift + Clear empties it, turning right switches
the chain on and left off, and a click or Back closes the page. With a chain on, Play starts on
its first pattern and each hands over to the next at the end of its phrase, round and round.
*Chain phrase* in global settings sets the phrase: Auto (the longest track, rounded up to a bar)
or 1, 2, 4, 8 or 16 bars. Picking a pattern by hand switches the chain off.

**Play** while playing does nothing: it never restarts the music. Bars are counted from Play, for
every track alike, so patterns, takes and queued changes all meet on the same bar lines.

**Tempo.** Hold Tempo and turn, 1 BPM a click, from 30 to 240 BPM, or tap Tempo two to four times
(a pause of more than 2 s starts the count again). Each pattern stores its tempo; *Tempo on
change* in global settings decides whether a pattern you pick brings its tempo with it: only when
stopped, always, or never.

## Arpeggiator

| To | Do |
|---|---|
| Switch it on or off | Tap Arp |
| Choose the mode | Arp + numbered key 1–6: Up, Down, UpDown, Random, Order, Poly |
| Choose 1–4 octaves | Arp + bank key |
| Choose its rate | Arp + the Time Div edit keys: slower, faster, triplet |
| Set its gate | Arp + Bend strip (nothing is bent while Arp is held) |
| Latch | Hold. New keys replace the latched ones |
| Open its settings | Arp + encoder click |
| Keep what it plays as a track | Shift + Arp (To Seq), with keys in the arp |

The arp plays on the channel the keys go to and stays in step with the tracks. Selecting another
track, or flipping between Track and Home, moves it to the new channel and lets go of latched
notes. Switching the arp off never stops the tracks or the clock, and switching Seq off never
stops the arp. It starts as Up, one octave, 1/16.

**Arp To Seq** (Shift + Arp) turns what the arp is playing into the selected track: its notes, in
order, one step each, with the arp's rate, gate and swing; the track keeps its channel.

- On an empty track while playing, the track takes over at the next bar: from then the arp is
  off, latched notes are let go, and the track plays the pattern with no note sounding twice.
- Stopped, the track is filled and the arp goes off; the clock does not start.
- On a track that has notes, it asks first (`T1 has notes`, `Again: replace`): Shift + Arp again
  within 3 s replaces it, with the pattern as it was at the first press.
- Seq is left as it is. Undo takes the track back.

**Arp settings:** Arp Length (1–64 steps, 16 to begin with: the pattern starts again after that
many), Arp Retrigger (On; Off lets it run on), Mode, Octaves, Time Division, Gate (10–90 %),
Swing (50–75 %).

## Chords

| To | Do |
|---|---|
| Switch chord mode on or off | Tap Chord |
| Choose a preset | Chord + turn |
| Teach it your own chord | Hold Chord and play up to eight keys (they do not sound); let go. Chord mode goes on with it |
| Open the chord page | Chord + encoder click |

Presets: User, Oct, 5th, Maj, min, sus2, sus4, Maj7, min7, Maj9, min9, Maj11, min11. The preset
starts on User, which is the key alone until you teach it a chord.

**Chord page:** Preset, Strum (0–80 ms from one note to the next, 0 to begin with), Strum Type
(Up, Alt Up, Down, Alt Down, Random) and Voicing (Off, On, Bass -1, Bass -2, Bass -3). Voicing
`On` keeps a run of chords in one register: notes of each new chord move an octave towards where
the last chord sounded. `Bass -1`, `-2` or `-3` adds the root that many octaves down.

Chords are recorded whole, and with the arp on, the arp runs over the chord of each key.

## Scales

**Shift + Chord** opens the scale page. With a scale on, a key outside it plays the nearest note
of the scale (the lower one when two are as near). This applies to everything the keys do: notes,
chords, the arp and recording. Notes already in a track stay as they are when you change the
scale.

| Setting | What it is |
|---|---|
| Global Scale, Global Root | Used by every pattern set to `Global`. Off and C to begin with |
| Pattern Scale | `Off`, `Global` (to begin with), a scale of its own, or `User`. Saved with the pattern |
| Pattern Root | The root of the pattern's own scale |

**User** is a scale you make. Open Pattern Scale for editing, turn to `User`, and press keys: each
key puts its note in or takes it out, in any octave. The display shows the twelve notes from the
root as cells, filled when they are in. The root always is.

Scales: Major, Minor, Dorian, Phrygian, Lydian, Mixolydian, Locrian, Harmonic Minor, Blues,
Pentatonic Major, Pentatonic Minor, Japanese, Gypsy, Arabic, Freygish.

## Strips, pedal and aftertouch

| Control | Sends |
|---|---|
| Bend strip | Pitch bend. It springs back to the centre when you let go |
| Mod strip | Mod wheel (CC 1). It stays where you leave it |
| Pedal | Sustain (CC 64) |
| Aftertouch | Channel pressure. Aft Sensitivity in global settings: Off, Low, Medium, High |
| Shift + Bend strip | **Gate** of the selected track, short at the bottom, long at the top. Sends nothing |
| Shift + Mod strip | **Spice** of the selected track. Sends nothing |
| Shift + three quick taps on the Mod strip | **Dice** |

**Spice** gives every step of the track its own change of velocity and gate length: a little at
the bottom of the strip, a lot at the top. Higher up, some steps drop out and some play an
octave up or down. The change is the same every time round, so it is a variation you can keep,
not noise. **Dice** deals new changes. Spice is also in track settings.

**Shift + Hold** is Transpose Hold: instead of playing, a key transposes the selected track (and
every track with Follows transpose on) by how far it is from the track's first note. The
transposition stays when you switch Transpose Hold off; play that first note in Transpose Hold to
take it back.

**Oct − and Oct +** move the keys an octave, up to three either way.

## Sync and MIDI

**Clock Receive** (global settings) chooses what the tempo follows: Auto, Internal, USB, MIDI Din
or Sync In. Auto uses its own clock until a clock arrives on USB or MIDI, or a pulse on the sync
input while stopped; it follows that, and goes back to its own clock two seconds after it stops.
Sync In expects one pulse per sixteenth. Following a clock, Play starts on its next pulse, and
MIDI Start or Continue start from the top. MK2000 always sends MIDI clock and the sync output, so
it passes the tempo on.

**MIDI Thru** passes what arrives on the MIDI input to the MIDI output and USB. **USB to MIDI**
passes what arrives on USB to the MIDI output. Clock, Start, Continue and Stop are not passed on,
and notes that come in do not reach the arp, recording or the CV outputs.

## CV outputs

Every note on **track 1's channel**, from any track, the keys or the arp, also plays on the pitch
and gate outputs; the newest note sets the pitch. The Bend strip moves the pitch output, and the
Mod strip and aftertouch drive the mod outputs set to ModWheel or Aftertouch. Global settings →
**CV Settings** (defaults in brackets):

| Setting | Values |
|---|---|
| Pitch Format | VoltOct, HertzVolt (VoltOct) |
| Pitch Ref | C-2 to C3 (C1) |
| Pitch Bend Range | 1–24 semitones (2) |
| Gate Format | S-trig, V-trig 5V, V-trig 12V (V-trig 5V) |
| Gate Retrig | Mono, Legato, Legato Slide (Legato) |
| Mod 1 Source, Mod 2 Source | Velocity, Aftertouch, ModWheel, Random, Pulse (Velocity, ModWheel) |
| Mod 1 Max Volt, Mod 2 Max Volt | 1–10 V (5) |
| Wheel Vibrato | 0–12 semitones in halves (0): how far the Mod strip wobbles the pitch output. CV only |
| Vibrato Rate | 0.3–10 Hz (1.0) |

The CV outputs have not been tried on a unit yet.

The outputs use your unit's factory calibration, read from where Arturia's firmware keeps it.
About (in global settings) says `CV: calibrated` when it was found.

## Global settings

Click the encoder with nothing held.

| Setting | Values (default) |
|---|---|
| Brightness | 1–10, of the button lights (10) |
| Pattern change | Next bar, At once (Next bar) |
| Chain phrase | Auto, 1, 2, 4, 8, 16 bars (Auto: the longest track, rounded up to a bar) |
| Tempo on change | When stopped, Always, Never (When stopped) |
| Overdub | Off, On (Off) |
| Rec Quantize | Off, On (On) |
| Rec Autom | Off, On (On) |
| Keys | Home, Track (Track) |
| Home channel | 1–16 (1) |
| Aft Sensitivity | Off, Low, Medium, High (Medium) |
| Clock Receive | Auto, Internal, USB, MIDI Din, Sync In (Auto) |
| MIDI Thru | Off, On (Off) |
| USB to MIDI | Off, On (Off) |
| CV Settings | Click to open; Back comes back |
| About | Click: version, free memory (`Free 12/31`, in sectors) and the CV calibration |

Settings are saved two seconds after the last change, once the clock is stopped.

## Every gesture

| Gesture | Does |
|---|---|
| Play, Stop | Start from the top (Play while playing does nothing), stop |
| Seq tap | Tracks on or off |
| Seq + bank key | Select track |
| Seq + numbered key 1–4 | Mute track (also on the step page) |
| Seq + numbered key 5–8 | Solo track while held |
| Seq + encoder turn | Step page |
| Seq + numbered key 9–16, on the step page | Page 1–8 of the steps |
| Seq + encoder click | Track settings |
| Arp tap | Arp on or off |
| Arp + numbered key 1–6 | Arp mode |
| Arp + bank key | Arp octaves |
| Arp + Time Div edit keys | Arp rate |
| Arp + Bend strip | Arp gate |
| Arp + encoder click | Arp settings |
| Chord tap | Chord mode on or off |
| Chord + keys | Learn the user chord |
| Chord + encoder turn | Chord preset |
| Chord + encoder click | Chord page |
| Mutate | New variation of the track; hold for more or less of it |
| Shift + Mutate | The original back |
| Shift + Arp | To Seq: the arp's pattern becomes the selected track |
| Shift + Chord | Scale page |
| Shift + Stop tap | Keys: Track or Home |
| Shift + Stop + numbered key | Home channel |
| Shift + Stop + Seq + numbered key | Selected track's channel |
| Shift + Stop + bank key, numbered key | That track's channel |
| Shift + Stop + turn | Home channel |
| Shift + bank key | Same pattern number in that bank |
| Shift + numbered key | Pattern |
| Shift + Seq | Save |
| Shift + Play | Chain page |
| Shift + Tempo, numbered key / turn | Track length in bars / steps |
| Shift + edit key | Time division, Nudge, Octave, Double, Quant, Reload, Clear, Undo |
| Shift + Record | Overdub on or off |
| Shift + Hold | Transpose Hold |
| Tempo + turn, Tempo taps | Tempo |
| Oct −, Oct + | Keys an octave down or up |
| Record | Step recording (stopped); while playing: arm a take for the next bar, again to finish it on a bar |
| Record, then Play | Count-in, then live recording |
| Hold | Latch; a rest in step recording and on the step page; the last pattern off the chain page |
| Encoder click | Global settings |
| Back | Leave a page, cancel saving, end recording |

## Lights

| Light | Meaning |
|---|---|
| Seq | The selected track's colour; bright when tracks play, dim when off |
| Arp, Chord | On when that mode is on |
| Mutate | On while the selected track is a variation |
| Play | Blinks on the beat while running |
| Stop | Dim while stopped |
| Record | Red while recording; blinking on the beat during the count-in and while a take is armed, quickly while it finishes; dim when Overdub is on |
| Hold | On when latched, blinking in Transpose Hold |
| Shift, Tempo | On while held |
| Oct − / + | Brighter per octave |
| Encoder | On while a page or the save page is open |

## Memory, and going back to Arturia's firmware

MK2000 keeps its patterns in a part of the unit's memory that Arturia's firmware never uses, and
never touches Arturia's patterns, settings or calibration. You can switch between the two
firmwares as often as you like: each finds its own patterns as it left them. Roughly 16 to 30
MK2000 patterns fit, depending on how full they are; About shows the free memory.

| What | Holds | Saved |
|---|---|---|
| A pattern | Its tempo, scale choice and four tracks, with their settings, mutes and steps | Only when you save it (Shift + Seq) |
| The settings | Global and CV settings, the global scale, arp and chord settings, Seq, Arp and Chord on or off, Overdub, the pattern last used | By themselves, two seconds after a change, once stopped |
| The chains | One per bank, and whether it is on | By themselves, when the chain page closes |

Not kept when you switch off: the selected track, the octave, Hold, Transpose Hold, solo.
