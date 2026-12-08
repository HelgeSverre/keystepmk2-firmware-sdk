#!/usr/bin/env python3
"""Checks that run the stock firmware and the SDK examples in the emulator.

    uv run --with unicorn tools/emutest.py                 # everything
    uv run --with unicorn tools/emutest.py stock cv        # only the checks whose name contains a word
    uv run --with unicorn tools/emutest.py --patterns export.keystep2    # also: patterns from a file

The SDK checks need the examples built (`just test` does that). Each check prints one line and
the exit status is the number of failures. These compare the emulator with itself and with the
few facts known from a real unit (docs/SYSEX.md); they say nothing about hardware.
"""

from __future__ import annotations

import argparse
import itertools
import os
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emu

ROOT = Path(__file__).resolve().parent.parent
STOCK = ROOT / "firmware/keystep_mk2__1_0_2.ks2fw"
ARTURIA = bytes([0xF0, 0x00, 0x20, 0x6B])
OP_VERSION, OP_READ_BLOCK = b"\xea\xf9", b"\x08\xdf"


def pack7(data: bytes) -> bytes:
    bits = "".join(f"{b:08b}"[::-1] for b in data)
    bits += "0" * (-len(bits) % 7)
    return bytes(int(bits[i : i + 7][::-1], 2) for i in range(0, len(bits), 7))


def unpack7(groups: bytes) -> bytes:
    bits = "".join(f"{g:07b}"[::-1] for g in groups)
    return bytes(int(bits[i : i + 8][::-1], 2) for i in range(0, len(bits) - 7, 8))


def boot(image: Path, ms: float, **kwargs) -> emu.Board:
    board = emu.Board(emu.load(image, False), **kwargs)
    board.run(ms)
    return board


def stock(**kwargs) -> emu.Board:
    board = boot(STOCK, 3000, **kwargs)
    board.stock_fonts = True  # the display reader matches the stock firmware's fonts on this one
    return board


def sdk(app: str, ms: float = 400, **kwargs) -> emu.Board:
    image = ROOT / os.environ.get("EMU_BUILD", "sdk/build") / app / f"{app}.img"  # EMU_BUILD: a frozen copy
    if not image.exists():
        raise FileNotFoundError(f"{image.relative_to(ROOT)} is not built: run `just build {app}`")
    return boot(image, ms, **kwargs)


def request(board: emu.Board, seq: int, op: bytes, args: bytes = b"", ms: float = 60) -> bytes | None:
    """One Arturia request over USB MIDI; the reply's CBOR, or None."""
    host = board.usb.host
    host.midi_send(ARTURIA + pack7(bytes([seq]) + op + args) + b"\xf7")
    board.run(ms)
    reply = host.midi_receive(40)
    if not reply.startswith(ARTURIA):
        return None
    body = unpack7(reply[4:-1])
    return body[1:] if body[0] == seq | 0x80 else None


def tap(board: emu.Board, control: str, hold: float = 80, after: float = 40) -> None:
    board.press(control)
    board.run(hold)
    board.release(control)
    board.run(after)


def clock_interval(board: emu.Board, ms: int) -> float:
    """Mean time between MIDI clock bytes on the DIN output over the next `ms`."""
    times, seen = [], len(board.midi_out)
    for _ in range(ms):
        board.run(1)
        times += [board.us / 1000] * board.midi_out[seen:].count(0xF8)
        seen = len(board.midi_out)
    return (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else 0.0


def pitch(note: int) -> int:
    """What the stock firmware puts on the pitch outputs with a blank calibration."""
    return (note - 36) * 65536 // 120


def near(value: float, target: float, tolerance: float) -> bool:
    return abs(value - target) <= tolerance


# ---- the stock firmware ----


def check_stock_usb() -> str:
    board = stock()
    info = board.usb.host.enumerate()
    assert (info["vendor"], info["product"], info["product_name"]) == (0x1C75, 0x0228, "KeyStep mk2"), info
    reply = request(board, 5, OP_VERSION)
    assert reply == b"\x691.0.2.782", reply  # the reply a real unit on 1.0.2 gave
    return "enumerates as 1C75:0228, version reply 1.0.2.782"


def check_stock_keys_cv() -> str:
    board = stock()
    board.usb.host.enumerate()
    seen = []
    for key in (0, 12, 31):
        board.midi_out.clear()
        board.press(f"k{key}")
        usb = board.usb.host.midi_receive(40)  # runs the board while the host polls
        out = board.outputs()
        assert bytes(board.midi_out[:2]) == bytes([0x90, 53 + key]), bytes(board.midi_out).hex(" ")
        assert usb[:2] == bytes([0x90, 53 + key]), usb.hex(" ")
        assert out["gate_pin"] == 1 and near(out["pitch"], pitch(53 + key), 2), out
        board.release(f"k{key}")
        board.usb.host.midi_receive(40)
        assert board.outputs()["gate_pin"] == 0, "gate still up after release"
        seen.append(out["pitch"])
    return f"keys send notes on DIN and USB, gate follows, pitch {seen}"


def check_stock_clock() -> str:
    board = stock()
    tap(board, "play")
    internal = clock_interval(board, 600)
    assert near(internal, 20.83, 0.3), internal  # 24 per quarter note at 120 BPM
    pulses = edges = 0
    for _ in range(500):
        board.run(1)
        level = board.outputs()["sync_clock"]
        edges += level and not pulses
        pulses = level
    assert 3 <= edges <= 5 and board.outputs()["sync_run"] == 1, edges  # one pulse per sixteenth
    return f"MIDI clock every {internal:.2f} ms, {edges} sync pulses in 0.5 s, run line up"


def check_stock_sync_in() -> str:
    board = stock()
    board.sync(0, False)
    board.run(100)
    tap(board, "play")
    board.midi_out.clear()
    for _ in range(40):  # a pulse every 50 ms: sixteenths at 300 BPM
        board.sync(0, True)
        board.run(10)
        board.sync(0, False)
        board.run(40)
    clocks = bytes(board.midi_out).count(0xF8)
    assert 200 <= clocks <= 250, clocks  # 6 per pulse; 96 if it had stayed on its own 120 BPM
    return f"follows the sync clock input: {clocks} MIDI clocks for 40 pulses"


def check_stock_din_in() -> str:
    board = stock()
    board.midi_in += [0x90, 60, 100]
    board.run(60)
    out = board.outputs()
    assert out["gate_pin"] == 1 and near(out["pitch"], pitch(60), 2), out
    board.midi_in += [0x80, 60, 0]
    board.run(60)
    assert board.outputs()["gate_pin"] == 0
    board.midi_out.clear()
    board.midi_in += [0xB0, 1, 90]
    board.run(60)
    assert bytes(board.midi_out) == bytes([0xB0, 1, 90]) and board.outputs()["mod2"] > 0
    return "a note on the DIN input drives pitch and gate; CC 1 passes through and moves Mod 2"


def check_stock_37() -> str:
    board = stock(keys37=True)
    assert not board.stopped
    notes = []
    for key in (0, 36):
        board.midi_out.clear()
        tap(board, f"k{key}", 40)
        notes.append(board.midi_out[1] if len(board.midi_out) > 1 else None)
    assert notes[0] is not None and notes[1] == notes[0] + 36, notes
    return f"strapped as the 37-key model: keys 0 and 36 send notes {notes}"


def check_patterns(path: Path) -> str:
    raw = path.read_bytes()
    blobs = {}
    for m in re.finditer(rb'"BINARY_FILE_(\d)_(\d+)_49152": "', raw):
        blobs[(int(m[1]) - 1) * 16 + int(m[2]) - 1] = raw[m.end() : m.end() + 4096]
    used = [n for n, blob in blobs.items() if blob != b"\xff" * 4096]
    assert used, "no patterns in the file"
    flash = bytearray(b"\xff" * 0x80000)
    for n, blob in blobs.items():
        flash[n * 0x1000 : (n + 1) * 0x1000] = blob
    board = stock(flash=bytes(flash))
    board.usb.host.enumerate()
    for index in (used[-1], used[0]):
        got = b""
        for seq in range(1, 140):
            reply = request(board, seq & 0x7F, OP_READ_BLOCK, bytes([index]) if index < 24 else bytes([0x18, index]))
            assert reply is not None, f"no answer for pattern {index} after {len(got)} bytes"
            if reply[0] != 0x58:
                break
            got += reply[2 : 2 + reply[1]]
        assert got == blobs[index], f"pattern {index} differs from flash block {index}"
    return f"patterns {used[-1]} and {used[0]} read over SysEx equal flash blocks of the same number"


# ---- the SDK examples ----


def check_sdk_usb() -> str:
    reference = stock().usb.host.enumerate()
    board = sdk("hello")
    host = board.usb.host
    info = host.enumerate()
    assert info["configuration"] == reference["configuration"]
    assert request(board, 5, OP_VERSION) == b"\x670.0.1.0"
    assert request(board, 6, b"\x2a\x89", b"\x19\x20\x00") is None  # other operations: no reply
    board.midi_out.clear()
    host.midi_send(bytes([0x90, 60, 100]))
    board.run(20)
    assert bytes(board.midi_out) == bytes([0x90, 60, 100])
    board.midi_in += [0x91, 64, 90]
    board.run(30)
    assert host.midi_receive(30) == bytes([0x91, 64, 90])
    return "stock descriptors, version reply 0.0.1.0, MIDI passes USB to DIN and back"


def check_sdk_cv() -> str:
    board = sdk("cv")
    board.press("k7")
    board.run(40)
    out = board.outputs()
    assert out["gate_pin"] == 1 and out["pitch"] == pitch(60), out
    board.release("k7")
    board.set_touch(0, 1.0)
    board.adc[:] = [3210, 1234]
    board.run(60)
    out = board.outputs()
    assert (out["gate_pin"], out["mod1"], out["mod2"]) == (0, 4095, 3210), out
    tap(board, "hold")
    assert board.outputs()["gate_format"] == 2
    return "pitch, gate, both mod outputs, gate format and the analog inputs"


def check_sdk_flash() -> str:
    board = sdk("flashtest", 1500)
    text = board.oled.render()
    assert not board.stopped and board.flash.dirty and text.strip(), "flashtest did not run"
    stock_area = bytes(board.flash.mem[:0x41000]) + bytes(board.flash.mem[0x60000:])
    assert stock_area == b"\xff" * len(stock_area), "a write landed outside the SDK area"
    return "flashtest wrote only inside 0x41000-0x5FFFF"


# ---- KeyStep MK2000 (docs/MK2000.md) ----


def hold(board: emu.Board, *controls: str) -> None:
    for control in controls:
        board.press(control)
        board.run(50)


def let_go(board: emu.Board, *controls: str) -> None:
    for control in controls:
        board.release(control)
        board.run(50)


def notes(board: emu.Board) -> list[tuple[int, int]]:
    """(channel, note) of every note on sent on DIN since the last call."""
    data = bytes(b for b in board.midi_out if b < 0xF8)
    board.midi_out.clear()
    return [(data[i] & 15, data[i + 1]) for i in range(0, len(data) - 2, 3) if data[i] & 0xF0 == 0x90]


def mk2000(**kwargs) -> emu.Board:
    board = sdk("mk2000", 1700, **kwargs)  # past the start-up screen
    board.midi_out.clear()
    return board


def mk_record_steps(board: emu.Board, keys: tuple[str, ...]) -> None:
    tap(board, "record")
    for key in keys:
        tap(board, key, 60, 60)
    tap(board, "record")
    board.midi_out.clear()


def check_mk_channels() -> str:
    board = mk2000()
    tap(board, "k12")
    assert notes(board) == [(0, 65)], "keys start on track 1's channel"
    hold(board, "shift", "stop")
    tap(board, "k12")  # the key numbered 9
    let_go(board, "stop", "shift")
    board.press("k12")
    board.run(60)
    hold(board, "shift")
    tap(board, "stop", 100)  # a tap: back to Track, while the key is still down
    let_go(board, "shift")
    board.release("k12")
    board.run(60)
    data = bytes(board.midi_out)
    assert data == bytes([0x98, 65, data[2], 0x88, 65, 0]), f"note off must follow its note on: {data.hex(' ')}"
    board.midi_out.clear()
    tap(board, "k12")
    assert notes(board) == [(0, 65)], "a tap of Shift + Stop returns the keys to the track"
    hold(board, "shift", "stop", "seq")
    tap(board, "k8")  # numbered 5: channel of the selected track
    let_go(board, "seq", "stop", "shift")
    tap(board, "k12")
    assert notes(board) == [(4, 65)]
    return "home channel, tap to flip, track channel, and a held note ends on the channel it started on"


def check_mk_sequence() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k7", "hold", "k5"))  # note, note, rest, note
    tap(board, "play", 40, 0)
    started = board.us - 40_000
    interval = clock_interval(board, 1000)
    played = [n for _c, n in notes(board)]
    assert near(interval, 20.83, 0.1), interval
    assert played[:6] == [53, 60, 58, 53, 60, 58], played  # four steps, the third a rest
    hold(board, "seq")
    tap(board, "k1")  # track 2
    let_go(board, "seq")
    tap(board, "record")  # an empty track: a free take, from the next bar until the bar after Record again
    board.run(2000 - (board.us - started) / 1000 % 2000 + 130)  # 130 ms into the next bar
    tap(board, "k20", 60)
    tap(board, "record")  # ends at the next bar: a take of one bar, 16 steps
    board.run(2000 - (board.us - started) / 1000 % 2000 + 50)
    board.midi_out.clear()
    board.run(4000)
    second = [n for c, n in notes(board) if c == 1]
    assert len(second) == 2 and set(second) == {73}, f"the live note comes round once per bar: {second}"
    hold(board, "seq")
    tap(board, "k4")  # mute track 1
    let_go(board, "seq")
    board.midi_out.clear()
    board.run(2100)  # a bar: track 2 plays once in it
    assert {c for c, _n in notes(board)} == {1}, "a muted track is silent"
    tap(board, "stop")
    assert bytes(board.midi_out)[-1] == 0xFC and board.outputs()["gate_pin"] == 0
    return f"step recording with a rest, clock every {interval:.2f} ms, live recording on track 2, mute"


def check_mk_patterns() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2"))
    hold(board, "shift")
    tap(board, "seq")
    let_go(board, "shift")
    tap(board, "encoder", 80, 900)  # confirm the Save Pattern page
    hold(board, "shift")
    tap(board, "k5")  # pattern 2: empty
    let_go(board, "shift")
    tap(board, "play", 40, 0)
    board.run(500)
    assert notes(board) == [], "an empty pattern plays nothing"
    hold(board, "shift")
    tap(board, "k4")  # back to pattern 1, at the wrap of track 1
    let_go(board, "shift")
    board.midi_out.clear()
    board.run(2600)
    assert [n for _c, n in notes(board)][:2] == [53, 55]
    tap(board, "stop")
    board.run(2500)  # settings are written a moment after stopping
    used = {i for i in range(0x80) if board.flash.mem[i << 12 : (i + 1) << 12] != b"\xff" * 0x1000}
    assert used and used <= set(range(0x41, 0x60)), f"sectors written: {sorted(map(hex, used))}"
    again = mk2000(flash=bytes(board.flash.mem))
    tap(again, "play", 40, 0)
    again.run(400)
    assert [n for _c, n in notes(again)][:2] == [53, 55], "the saved pattern is back after a restart"
    return "save, switch to an empty pattern and back while playing, and the pattern survives a restart"


def turn(board: emu.Board, detents: int) -> None:
    board.turn(detents)
    encoder = board.encoders[0]
    for _ in range(400):  # a long turn takes the model about 12 ms a quarter detent
        if encoder.position == encoder.target:
            break
        board.run(20)
    board.run(200)


def timed_notes(board: emu.Board, ms: int) -> list[tuple[float, int]]:
    """(milliseconds from now, note) of every note on sent on DIN in the next `ms`."""
    found, start, seen = [], board.us / 1000, 0
    board.midi_out.clear()
    for _ in range(ms):
        board.run(1)
        data = bytes(b for b in board.midi_out if b < 0xF8)
        for i in range(seen, len(data) - 2, 3):
            if data[i] & 0xF0 == 0x90:
                found.append((board.us / 1000 - start, data[i + 1]))
        seen = len(data) - len(data) % 3
    board.midi_out.clear()
    return found


_readers: dict[bool, object] = {}


def reader(board: emu.Board):
    """The display reader for this board's fonts: the stock firmware's, or the SDK's."""
    stock_fonts = getattr(board, "stock_fonts", False)
    if stock_fonts not in _readers:
        import screentext

        _readers[stock_fonts] = screentext.Reader() if stock_fonts else screentext.Reader.sdk()
    return _readers[stock_fonts]


def small_text(board: emu.Board) -> str:
    """The text on the display in the small font, which reads reliably; the large font's 1, l
    and I look alike."""
    return "   ".join(text for _y, _x, height, text in reader(board).read_lines(board) if height < 12)


def step_field(board: emu.Board, field: int, detents: int) -> None:
    """Inside a step, at Velocity: go to a field, change it, and go back to Velocity."""
    turn(board, field)
    tap(board, "encoder")
    turn(board, detents)
    tap(board, "encoder")
    turn(board, -field)


def check_mk_step_page() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2"))  # F3, G3
    hold(board, "seq")
    turn(board, 1)  # opens the step page of track 1 on step 1
    let_go(board, "seq")
    assert "T1 Step 1" in small_text(board), small_text(board)
    tap(board, "encoder")  # into step 1
    step_field(board, 3, 2)  # Ratchet 1 -> 3
    tap(board, "back")
    turn(board, 1)  # step 2 (Seq + numbered keys 1-8 mute and solo here)
    assert "T1 Step 2" in small_text(board), small_text(board)
    tap(board, "encoder")
    board.midi_out.clear()
    tap(board, "k7")  # replaces G3 with C4, heard on track 1's channel
    assert notes(board) == [(0, 60)]
    tap(board, "back")
    tap(board, "back")
    board.press("play")  # the first hit comes while Play is still down
    played = timed_notes(board, 260)
    board.release("play")
    tap(board, "stop")
    assert [n for _t, n in played][:4] == [53, 53, 53, 60], played
    gaps = [b - a for (a, _), (b, _) in itertools.pairwise(played[:4])]
    assert all(near(g, 125 / 3, 3) for g in gaps), gaps  # a 125 ms step in three
    hold(board, "seq")
    turn(board, 1)
    let_go(board, "seq")
    hold(board, "seq")
    tap(board, "k1")  # the Seq layer still works over the page: track 2
    let_go(board, "seq")
    assert "T2 Step 1" in small_text(board), small_text(board)
    hold(board, "seq")
    tap(board, "k0")
    let_go(board, "seq")
    tap(board, "play", 40, 0)  # edits are made while it plays
    turn(board, 1)
    tap(board, "encoder")  # into step 2 of track 1
    step_field(board, 2, -20)  # Probability 100 -> 0
    turn(board, 3)  # at Ratchet the line below shows velocity, gate and probability
    assert re.search(r"\bP(rob)? 0\b", small_text(board)), small_text(board)  # shorter names when it is full
    tap(board, "back")
    tap(board, "back")
    board.midi_out.clear()
    board.run(600)
    tap(board, "stop")
    assert {n for _c, n in notes(board)} == {53}, "a step with probability 0 is silent"
    return "ratchet 3 plays three hits 42 ms apart, keys replace a step's notes, probability 0 is silent"


def check_mk_track_settings() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    hold(board, "seq")
    tap(board, "encoder")
    let_go(board, "seq")
    assert "T1 Settings" in small_text(board), small_text(board)
    menu_set(board, "Direction", 1)
    assert "Reverse" in small_text(board), small_text(board)
    tap(board, "back")
    tap(board, "play", 40, 0)
    board.run(1000)
    tap(board, "stop")
    played = [n for _c, n in notes(board)]
    assert played[:8] == [58, 57, 55, 53] * 2, played
    return "track settings: Direction Reverse plays the steps backwards"


def check_mk_global_settings() -> str:
    board = mk2000()
    tap(board, "encoder")
    assert "Global Settings" in small_text(board), small_text(board)
    tap(board, "encoder")  # Brightness: 10 of 10 to 5 of 10, and the lights follow at once
    turn(board, -5)
    tap(board, "encoder")
    assert board.leds[1][51 - 39] == (70, 70, 70), board.leds[1][51 - 39]  # the encoder's light
    turn(board, 1)  # Pattern change
    tap(board, "encoder")
    turn(board, 1)
    tap(board, "encoder")
    assert "At once" in small_text(board), small_text(board)
    menu_to(board, "About")  # the last entry
    tap(board, "encoder")
    assert "/31" in small_text(board) and "CV: no calib" in small_text(board), small_text(board)
    tap(board, "back")
    tap(board, "back")
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    tap(board, "play", 40, 0)
    board.run(150)
    board.midi_out.clear()
    hold(board, "shift")
    tap(board, "k5")  # pattern 2, empty: takes over at once instead of at the wrap
    let_go(board, "shift")
    board.run(400)
    assert notes(board) == [], "the old pattern went on playing"
    return "brightness applies to the lights at once, About shows the free memory, Pattern change At once"


def check_mk_chain() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2"))  # pattern 1: F3 G3
    hold(board, "shift")
    tap(board, "seq")
    let_go(board, "shift")
    tap(board, "encoder", 80, 900)
    hold(board, "shift")
    tap(board, "k5")
    let_go(board, "shift")
    mk_record_steps(board, ("k7",))  # pattern 2: C4
    hold(board, "shift")
    tap(board, "seq")
    let_go(board, "shift")
    tap(board, "encoder", 80, 900)
    hold(board, "shift")
    tap(board, "play")
    tap(board, "k8")  # Shift still down from opening the page: the key goes to the chain
    assert "1 of 32" in small_text(board), small_text(board)
    tap(board, "k30")  # Shift + Clear empties it
    let_go(board, "shift")
    assert "0 of 32" in small_text(board), small_text(board)
    for key in ("k4", "k4", "k5", "k4", "k6"):
        tap(board, key)
    tap(board, "hold")  # takes the 3 off again
    turn(board, 1)
    shown = small_text(board).replace("0n", "On")  # the small font's O and 0 look alike
    assert "1 1 2 1" in shown and "4 of 32" in shown and "Chain On" in shown, shown
    tap(board, "encoder", 80, 900)  # closes the page and saves the chain
    # 1 1 2 1, the second 1 played again rather than skipped. Chain phrase Auto: each entry plays
    # its longest track rounded up to a bar, so the two-step pattern plays eight times.
    bar = {1: [53, 55] * 8, 2: [60] * 16}
    order = bar[1] + bar[1] + bar[2] + bar[1]
    tap(board, "play", 40, 0)
    board.run(8300)
    tap(board, "stop")
    played = [n for _c, n in notes(board)]
    assert played[: len(order) + 1] == order + [53], played
    again = mk2000(flash=bytes(board.flash.mem))
    tap(again, "play", 40, 0)
    again.run(2100)
    played = [n for _c, n in notes(again)]
    assert played[:17] == bar[1] + [53], f"the chain after a restart: {played}"
    hold(again, "shift")
    tap(again, "k4")  # picking a pattern by hand switches the chain off
    let_go(again, "shift")
    again.run(2100)  # pattern 1 takes over at the next bar
    again.midi_out.clear()
    again.run(1000)
    played = [n for _c, n in notes(again)]
    assert len(played) >= 7 and set(played) == {53, 55}, played
    return "chain 1 1 2 1 plays in order and wraps, survives a restart, and a pattern picked by hand ends it"


def check_mk_play_again() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))  # F G A Bb
    board.midi_out.clear()
    tap(board, "play", 40, 0)
    board.run(300)
    tap(board, "play", 40, 0)  # while playing: changes nothing
    board.run(400)
    tap(board, "stop")
    played = [n for _c, n in notes(board)]
    assert played[:6] == [53, 55, 57, 58, 53, 55], f"Play while playing restarted the pattern: {played}"
    return "Play while playing goes on where it was"


def check_mk_looper() -> str:
    board = mk2000()
    tap(board, "play", 40, 0)
    started = board.us - 40_000

    def to(ms: float) -> None:
        """Run until `ms` after Play."""
        board.run(ms - (board.us - started) / 1000)

    def select(track_key: str) -> None:
        hold(board, "seq")
        tap(board, track_key)
        let_go(board, "seq")

    to(100)
    tap(board, "record")  # track 1 is empty: a free take, armed for the bar at 2 s
    to(1960)
    tap(board, "k0", 60, 0)  # F3, 40 ms before the bar: kept for the first step
    to(2130)
    tap(board, "k2", 60, 0)  # G3 on step 2
    to(4100)
    tap(board, "record")  # 100 ms after the bar: the take ends on that bar, one bar long
    to(4200)
    times = timed_notes(board, 4000)
    heard = [n for _t, n in times]
    assert heard[:3] == [53, 55, 53], f"a one-bar loop of F3 and G3: {times}"
    assert near(times[1][0] - times[0][0], 125, 6) and near(times[2][0] - times[0][0], 2000, 6), times

    select("k1")  # track 2, empty
    to(8300)
    tap(board, "record")  # armed for 10 s
    to(10_400)
    tap(board, "record")  # nothing played: it ends at the bar at 12 s and the track is as it was
    seen = False
    for _ in range(50):
        board.run(50)
        seen = seen or shows(board, "Nothing recorded")
    assert seen, all_text(board)

    to(14_100)
    tap(board, "record")  # track 2 again: armed for 16 s
    to(16_130)
    tap(board, "k4", 60, 0)  # A3 on track 2, step 2
    to(16_500)
    select("k2")  # track 3: track 2's take ends at 18 s, track 3's begins there
    tap(board, "k20", 60, 0)  # goes to track 3 now, before its take: not recorded anywhere
    to(18_250)
    tap(board, "k5", 60, 0)  # Bb3 on track 3, step 3
    to(18_400)
    tap(board, "record")  # track 3's take ends at 20 s
    to(20_100)
    board.midi_out.clear()
    to(22_100)
    played = notes(board)
    assert (1, 57) in played and (2, 58) in played, f"track 2 kept A3, track 3 got Bb3: {played}"
    assert (2, 73) not in played and (1, 73) not in played and (1, 58) not in played, played

    select("k3")  # track 4
    tap(board, "record")  # armed for 24 s
    to(24_380)
    tap(board, "k7", 60, 0)  # C4 on track 4, step 4
    to(25_000)
    tap(board, "stop")  # ends the take: one bar, the note kept
    assert not shows(board, "Nothing recorded"), all_text(board)
    board.midi_out.clear()
    tap(board, "play", 40, 0)
    board.run(2100)
    assert (3, 60) in notes(board), f"Stop kept the take: {notes(board)}"
    tap(board, "stop")
    return "free takes start on the bar, keep a note played just before it, end on a bar or at Stop; an empty take changes nothing; a track change hands over at the bar"


def check_mk_lengths() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))  # F3 G3 A3 Bb3: four steps
    hold(board, "shift", "tempo")
    assert shows(board, "4 steps"), all_text(board)
    tap(board, "k5")  # the numbered key 2: two bars, at once while stopped
    assert shows(board, "2 bars") and shows(board, "32 steps"), f"bars large, steps beside: {all_text(board)}"
    turn(board, 4)
    assert shows(board, "2 bars + 4") and shows(board, "36 steps"), all_text(board)
    turn(board, -4)
    let_go(board, "tempo", "shift")
    times = [t for t, _c, _n, v in play_from_top(board, 4300) if v]
    assert near(times[4] - times[0], 4000, 6), f"the four steps, then two bars on: {times}"
    shift_key(board, "k31")  # Undo
    hold(board, "shift", "tempo")
    assert shows(board, "4 steps"), f"Undo: four steps again {all_text(board)}"
    let_go(board, "tempo", "shift")

    tap(board, "play", 40, 0)  # while playing, length and division wait for the end of the track's loop
    board.run(130)
    hold(board, "shift", "tempo")
    turn(board, 1)  # five steps
    assert shows(board, "5 steps"), all_text(board)
    let_go(board, "tempo", "shift")
    board.run(1000)
    times = [t for t, _n in timed_notes(board, 1300)]
    gaps = [round(b - a) for a, b in itertools.pairwise(times)]
    assert any(near(g, 250, 6) for g in gaps) and all(near(g, 125, 6) or near(g, 250, 6) for g in gaps), (
        f"five steps, the fifth a rest: {gaps}"
    )
    shift_key(board, "k21")  # Time Div faster (the boxed NEXT LOOP under it is dark text the reader skips)
    assert shows(board, "Time Div") and shows(board, "1/32"), all_text(board)
    board.run(1300)
    times = [t for t, _n in timed_notes(board, 700)]
    gaps = [round(b - a) for a, b in itertools.pairwise(times)]
    assert all(near(g, 62.5, 4) or near(g, 125, 4) for g in gaps), f"1/32 from the next loop: {gaps}"
    tap(board, "stop")
    return "Shift + Tempo: n bars on the numbered keys, steps on the encoder, Undo; length and Time Div wait for the track's loop while playing"


def check_mk_step_page_mute() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0",))
    hold(board, "seq")
    tap(board, "k1")
    let_go(board, "seq")
    mk_record_steps(board, ("k7",))  # track 2: C4 on channel 2
    hold(board, "seq")
    turn(board, 1)  # the step page of track 2
    let_go(board, "seq")
    tap(board, "play", 40, 0)
    board.run(300)
    hold(board, "seq")
    tap(board, "k5")  # Seq + numbered 2 on the step page: mute track 2, as on Home
    let_go(board, "seq")
    assert "T2 Step 1" in small_text(board), f"the page stays: {small_text(board)}"
    board.run(200)
    heard = set(notes(board) and [])
    board.midi_out.clear()
    board.run(600)
    heard = {c for c, _n in notes(board)}
    assert heard == {0}, f"only track 1 sounds: {heard}"
    hold(board, "seq")
    tap(board, "k5")
    let_go(board, "seq")
    board.run(600)
    assert {c for c, _n in notes(board)} == {0, 1}, "track 2 again"
    tap(board, "stop")
    return "Seq + numbered 1-4 mutes over the step page without leaving it"


def check_mk_arp_rate_gate() -> str:
    board = mk2000()
    tap(board, "arp")
    hold(board, "arp")
    tap(board, "k21")  # Arp + Time Div faster: the arp's rate
    assert shows(board, "1/32"), all_text(board)
    let_go(board, "arp")
    board.run(1300)
    board.press("k7")
    times = timed_notes(board, 500)
    board.release("k7")
    gaps = [round(b - a) for (a, _), (b, _) in itertools.pairwise(times)]
    assert gaps and all(near(g, 62.5, 4) for g in gaps), f"1/32 at 120: {gaps}"
    board.run(1300)
    hold(board, "arp")
    board.set_touch(1, 0.9)  # Arp + Bend strip: the gate
    board.run(100)
    gate = re.search(r"Gate (\d+) %", all_text(board))
    assert gate and int(gate.group(1)) > 50, f"the gate from the strip: {all_text(board)}"
    data = sent(board)
    board.set_touch(1, None)
    let_go(board, "arp")
    assert not any(b & 0xF0 == 0xE0 for b in data), f"no bend while it sets the gate: {data.hex()}"
    return "Arp + Time Div keys set the arp's rate, Arp + Bend strip its gate"


def check_mk_arp_record() -> str:
    board = mk2000()
    tap(board, "arp")
    tap(board, "play", 40, 0)
    board.run(100)
    tap(board, "record")  # a free take on track 1, from the bar at 2 s
    board.press("k7")  # C4 held: the arp plays it on the 1/16 grid
    board.press("k11")
    board.run(1850 + 2000)
    tap(board, "record")  # ends at the bar at 4 s
    board.release("k7")
    board.release("k11")
    board.run(300)
    tap(board, "arp")  # the arp off: what plays is the track
    tap(board, "stop")
    heard = played(board, 1000)
    assert set(heard) == {60, 64} and len(heard) >= 8, f"the arp's notes on every 1/16 step: {heard}"
    assert all(a != b for a, b in itertools.pairwise(heard)), f"in the arp's order, Up: {heard}"
    return "a take with the arp on records what the arp played"


def check_mk_arp_to_seq_playing() -> str:
    board = mk2000()
    tap(board, "arp")
    tap(board, "play", 40, 0)
    board.run(300)
    for key in ("k7", "k11"):
        board.press(key)
        board.run(20)
    board.run(300)
    shift_key(board, "arp")  # Arp To Seq while playing: the track takes over at the next bar
    for key in ("k7", "k11"):
        board.release(key)
    board.run(2000)
    board.midi_out.clear()
    board.run(1000)
    heard = [n for _c, n in notes(board)]
    assert set(heard) == {60, 64} and len(heard) == 8, f"the track plays the arp's notes once, not twice: {heard}"
    tap(board, "arp")  # the arp again, on a track that has notes now: Arp To Seq asks first
    board.press("k9")
    board.run(300)
    shift_key(board, "arp")
    assert shows(board, "has notes"), all_text(board)
    board.release("k9")
    board.midi_out.clear()
    board.run(500)
    tap(board, "stop")
    board.run(100)
    assert balanced(bytes(board.midi_out)), "nothing left sounding"
    return "while playing, Arp To Seq hands over at the bar with no doubled or hanging notes; a track with notes asks first"


def check_mk_handover() -> str:
    board = mk2000()
    board.set_touch(1, 1.0)  # bend up on track 1's channel
    board.run(100)
    board.midi_out.clear()
    hold(board, "seq")
    tap(board, "k1")  # track 2: the keys and the strips go to channel 2
    let_go(board, "seq")
    board.run(100)
    data = bytes(b for b in board.midi_out if b < 0xF8)
    assert bytes([0xE0, 0x00, 0x40]) in data, f"channel 1 bend back to the centre: {data.hex()}"
    assert any(data[i] == 0xE1 and data[i + 2] > 0x40 for i in range(len(data) - 2)), (
        f"and up on channel 2: {data.hex()}"
    )
    board.set_touch(1, None)
    return "a held Bend strip is centred on the old channel and sent on the new one when the track changes"


def check_mk_undo_group() -> str:
    board = mk2000()
    mk_record_steps(board, ("k7",))
    for _ in range(3):
        shift_key(board, "k26")  # Octave + three times in a row: one undo
    assert played(board, 300)[:1] == [96], "three octaves up"
    shift_key(board, "k31")
    assert played(board, 300)[:1] == [60], "one Undo takes all three back"
    return "repeated adjustments are undone in one step"


def check_mk_acceptance() -> str:
    """The workflow the redesign is for: four synths at 138 BPM, built up without stopping or a menu."""
    board = mk2000()
    hold(board, "tempo")
    turn(board, 18)  # 120 -> 138
    let_go(board, "tempo")
    assert shows(board, "138.0"), all_text(board)
    bar = 4 * 60_000 / 138
    tap(board, "play", 40, 0)
    started = board.us - 40_000

    def to_bar(n: float) -> None:
        board.run(n * bar - (board.us - started) / 1000)

    def select(key: str) -> None:
        hold(board, "seq")
        tap(board, key)
        let_go(board, "seq")

    to_bar(0.5)
    tap(board, "record")  # track 1, empty: a free take from bar 1
    to_bar(1.05)
    for key in ("k0", "k4", "k7", "k4"):  # a bass line on the beats
        tap(board, key, 60, bar / 4 - 60)
    tap(board, "record")  # ends on bar 2: one bar, looping
    select("k1")  # track 2: a two-bar take
    to_bar(2.5)
    tap(board, "record")
    to_bar(3.05)
    for key in ("k12", "k14", "k16", "k19", "k16", "k14"):
        tap(board, key, 80, bar / 3 - 80)
    tap(board, "record")
    to_bar(5.2)
    select("k2")  # track 3: the arp's pattern, handed over at a bar
    tap(board, "arp")
    for key in ("k11", "k14", "k18"):
        board.press(key)
        board.run(15)
    board.run(300)
    shift_key(board, "arp")
    for key in ("k11", "k14", "k18"):
        board.release(key)
    to_bar(6.3)
    select("k3")  # track 4: two bars chosen first, then recorded into
    hold(board, "shift", "tempo")
    tap(board, "k5")
    let_go(board, "tempo", "shift")
    tap(board, "record")
    to_bar(7.1)
    tap(board, "k9", 60, 0)
    to_bar(7.6)
    tap(board, "record")
    hold(board, "seq")
    tap(board, "k4")  # mute track 1 for a bar, at once
    let_go(board, "seq")
    to_bar(9)
    hold(board, "seq")
    tap(board, "k4")
    let_go(board, "seq")
    board.midi_out.clear()
    window = board.us
    to_bar(11)
    window = (board.us - window) / 1000
    data = bytes(board.midi_out)
    heard = {c for c, _n in notes(board)}
    assert heard == {0, 1, 2, 3}, f"four tracks on four channels: {heard}"
    clocks = data.count(0xF8)
    assert near(clocks, window / (60_000 / 138 / 24), 2), f"the clock never stopped: {clocks} clocks in {window:.0f} ms"
    assert 0xFC not in data and 0xFA not in data, "no Stop or Start was sent along the way"
    tap(board, "stop")
    board.run(100)
    assert balanced(bytes(board.midi_out)), "nothing left sounding"
    return "four tracks at 138 BPM: two free takes, Arp To Seq, a fixed two-bar take and a mute, without stopping"


def check_mk_program() -> str:
    """Program and bank select per track: MIDI 1.0 order, when they go out, and the hold on a clash."""
    board = mk2000()
    mk_record_steps(board, ("k7",))  # track 1: C4, channel 1

    def out() -> bytes:  # without the clock, with Start and Stop
        data = bytes(b for b in board.midi_out if b != 0xF8)
        board.midi_out.clear()
        return data

    full = bytes([0xB0, 0, 0, 0xB0, 32, 2, 0xC0, 12])
    hold(board, "seq")
    tap(board, "encoder")
    let_go(board, "seq")
    out()
    menu_set(board, "Program", 13)  # Off -> 13: Program Change 12 when the edit ends
    menu_set(board, "Bank MSB", 1)  # Off -> 0
    menu_set(board, "Bank LSB", 3)  # Off -> 2
    sent_ = out()
    assert sent_ == bytes([0xC0, 12, 0xB0, 0, 0, 0xC0, 12]) + full, (
        f"bank MSB, LSB, program, nothing between: {sent_.hex(' ')}"
    )
    menu_to(board, "Program")
    assert shows(board, "13"), all_text(board)

    tap(board, "play", 40, 0)  # Send program On load: Play sends nothing
    board.run(200)
    tap(board, "stop")
    assert 0xC0 not in out(), "On load: not on Play"
    menu_set(board, "Send program", 1)  # Load + Play
    out()
    tap(board, "play", 40, 0)
    board.run(200)
    tap(board, "stop")
    data = out()
    assert full in data and data.index(full) < data.index(0xFA) < data.index(0x90), (
        f"Load + Play: the program before MIDI Start and the first note: {data.hex(' ')}"
    )

    tap(board, "back")
    hold(board, "seq")
    tap(board, "k1")  # track 2
    tap(board, "encoder")
    let_go(board, "seq")
    menu_set(board, "Channel", -1)  # channel 1, as track 1
    out()
    menu_set(board, "Program", 7)  # a different program on track 1's channel: held
    assert not any(b & 0xF0 == 0xC0 for b in out()), "held: nothing sent"
    menu_to(board, "Program")
    assert shows(board, "held: T1 on ch 1"), all_text(board)
    menu_set(board, "Channel", 2)  # channel 3: the clash is over
    assert out()[-2:] == bytes([0xC2, 6]), "freed: sent on its own channel"
    menu_to(board, "Program")
    assert not shows(board, "held"), all_text(board)
    tap(board, "back")

    save_pattern(board)  # pattern 1: track 1 program 13, track 2 program 7 on channel 3
    shift_key(board, "k5")  # pattern 2, empty: the programs come along, already set, so nothing is sent
    assert not any(b & 0xF0 == 0xC0 for b in out()), "a new pattern keeps the programs"
    hold(board, "seq")
    tap(board, "k0")  # track 1
    tap(board, "encoder")
    let_go(board, "seq")
    menu_set(board, "Program", 7)  # track 1: 20
    tap(board, "back")
    mk_record_steps(board, ("k9",))  # D4
    save_pattern(board)
    out()
    shift_key(board, "k4")  # pattern 1 while stopped: only track 1 differs
    data = out()
    assert data == full, f"loading sends what changed: {data.hex(' ')}"
    tap(board, "play", 40, 0)
    board.run(300)
    out()
    shift_key(board, "k5")  # pattern 2 at the next bar: its program before its first note
    board.run(2000)
    data = out()
    change = bytes([0xB0, 0, 0, 0xB0, 32, 2, 0xC0, 19])
    assert change in data and data.index(change) < data.index(0x90, data.index(change)), data.hex(" ")
    tap(board, "stop")

    shift_key(board, "k4")
    board.run(2500)  # the slot in use, saved with the settings
    again = sdk("mk2000", 1700, flash=bytes(board.flash.mem))  # keeps what start-up sent
    data = bytes(b for b in again.midi_out if b < 0xF8)
    assert full in data and bytes([0xC2, 6]) in data, f"start-up sends the pattern's programs: {data.hex(' ')}"
    return "bank MSB, LSB and program back to back; on load, on Play when set, at the bar; a clash held until it ends"


def check_mk_identity() -> str:
    board = mk2000()
    info = board.usb.host.enumerate()
    assert info["product_name"] == "KeyStep MK2000", info["product_name"]
    assert request(board, 5, OP_VERSION) == b"\x670.1.0.0"
    return "enumerates as KeyStep MK2000 and answers the version request with 0.1.0.0"


def balanced(data: bytes) -> bool:
    """Every note on in a DIN capture has its note off, on the same channel."""
    data = bytes(b for b in data if b < 0xF8)
    sounding: set[tuple[int, int]] = set()
    for i in range(0, len(data) - 2, 3):
        key = (data[i] & 15, data[i + 1])
        if data[i] & 0xF0 == 0x90 and data[i + 2]:
            if key in sounding:
                return False
            sounding.add(key)
        else:
            sounding.discard(key)
    return not sounding


def check_mk_arp() -> str:
    board = mk2000()
    tap(board, "arp")
    for key in ("k7", "k11", "k14"):  # C4, E4, G4
        board.press(key)
        board.run(20)
    board.run(800)
    up = [n for _c, n in notes(board)]
    assert up[:6] == [60, 64, 67, 60, 64, 67], up
    hold(board, "arp")
    tap(board, "k5")  # numbered 2: Down
    tap(board, "k1")  # bank key 2: two octaves
    let_go(board, "arp")
    board.midi_out.clear()
    board.run(900)
    down = [n for _c, n in notes(board)]
    assert set(down) == {60, 64, 67, 72, 76, 79} and any(a > b for a, b in itertools.pairwise(down)), down
    tap(board, "hold")  # latch, then let go of the keys
    for key in ("k7", "k11", "k14"):
        board.release(key)
    board.run(600)
    board.midi_out.clear()
    board.run(500)
    assert len(notes(board)) >= 3, "the latched arp keeps running with no key down"
    hold(board, "shift", "stop")
    tap(board, "k12")  # home channel 9 while it runs
    let_go(board, "stop", "shift")
    board.run(300)
    tail = bytes(board.midi_out)
    board.midi_out.clear()
    board.run(400)
    assert notes(board) == [] and balanced(tail), "the keys went elsewhere: the latched notes end, none left on"
    board.press("k7")  # a key now: the arp plays it on the home channel
    board.run(20)
    board.release("k7")  # and Hold keeps it
    board.midi_out.clear()
    board.run(500)
    heard = notes(board)
    assert heard and {c for c, _n in heard} == {8}, f"the arp follows the keys to the home channel: {heard}"
    board.midi_out.clear()
    tap(board, "arp")  # off
    board.run(300)
    tail = bytes(board.midi_out)
    board.midi_out.clear()
    board.run(400)
    assert notes(board) == [] and balanced(tail), "silent once the arp is off, with nothing left sounding"
    tap(board, "hold")  # latch off
    board.press("k7")
    board.run(60)
    tap(board, "hold")  # latch the played note
    board.release("k7")
    board.run(100)
    held = bytes(board.midi_out)
    tap(board, "hold")
    assert held.count(0x98) == 1 and 0x88 not in held and bytes(board.midi_out).count(0x88) == 1, (
        "Hold latches a played note"
    )
    return "Up over three keys, Down over two octaves, latch, a channel change ends the latched notes and the arp follows it, Hold latches notes"


def all_text(board: emu.Board) -> str:
    """Every line on the display, with the large font's look-alikes 1, l and I folded into l."""
    small_text(board)
    return re.sub("[1I]", "l", "   ".join(text for _y, _x, _h, text in reader(board).read_lines(board)))


def shows(board: emu.Board, words: str) -> bool:
    return re.sub("[1I]", "l", words) in all_text(board)


def shift_key(board: emu.Board, key: str) -> None:
    hold(board, "shift")
    tap(board, key)
    let_go(board, "shift")


def play_from_top(board: emu.Board, ms: int) -> list[tuple[float, int, int, int]]:
    """Play for `ms` and stop: (milliseconds, channel, note, velocity) of each note message, 0 for an off."""
    found, seen = [], 0
    board.midi_out.clear()
    board.press("play")
    start = board.us / 1000
    for i in range(ms):
        board.run(1)
        if i == 40:
            board.release("play")
        data = bytes(b for b in board.midi_out if b < 0xF8)
        for at in range(seen, len(data) - 2, 3):
            on = data[at] & 0xF0 == 0x90
            found.append((board.us / 1000 - start, data[at] & 15, data[at + 1], data[at + 2] if on else 0))
        seen = len(data) - len(data) % 3
    tap(board, "stop")
    board.midi_out.clear()
    return found


def played(board: emu.Board, ms: int = 560) -> list[int]:
    return [note for _t, _c, note, velocity in play_from_top(board, ms) if velocity]


def menu_to(board: emu.Board, name: str) -> None:
    """In a menu, not editing: turn to the entry called `name`."""
    for direction in (1, -1):
        for _ in range(24):
            if shows(board, name):
                return
            turn(board, direction)
    raise AssertionError(f"no menu entry {name!r}: {all_text(board)}")


def menu_set(board: emu.Board, name: str, detents: int) -> None:
    menu_to(board, name)
    tap(board, "encoder")
    turn(board, detents)
    tap(board, "encoder")


def save_pattern(board: emu.Board) -> None:
    shift_key(board, "seq")
    tap(board, "encoder", 80, 900)


def check_mk_edit_keys() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    base = [53, 55, 57, 58]
    save_pattern(board)
    assert played(board)[:4] == base
    shift_key(board, "k24")
    assert played(board)[:4] == [58, 53, 55, 57], "Nudge + moves every step one later"
    shift_key(board, "k23")
    shift_key(board, "k23")
    assert played(board)[:4] == [55, 57, 58, 53], "Nudge -"
    shift_key(board, "k31")
    assert played(board)[:4] == base, "Undo takes the last nudge back"
    shift_key(board, "k26")
    assert played(board)[:4] == [n + 12 for n in base], "Octave +"
    shift_key(board, "k25")
    shift_key(board, "k25")
    assert played(board)[:4] == [n - 12 for n in base], "Octave -"
    shift_key(board, "k26")
    shift_key(board, "k27")  # Double: eight steps
    hold(board, "shift", "tempo")
    assert shows(board, "8 steps"), all_text(board)
    let_go(board, "tempo", "shift")
    assert played(board, 1100)[:8] == base * 2
    for key, gap in (("k21", 62.5), ("k20", 125), ("k20", 250), ("k21", 125), ("k22", 250 / 3), ("k22", 125)):
        shift_key(board, key)
        times = [t for t, _c, _n, v in play_from_top(board, 700) if v]
        gaps = [b - a for a, b in itertools.pairwise(times)]
        assert gaps and all(near(g, gap, 2.5) for g in gaps), f"{key}: steps {gap} ms apart, got {gaps}"
    shift_key(board, "k30")
    assert played(board) == [], "Clear empties the track"
    shift_key(board, "k31")
    assert played(board, 1100)[:8] == base * 2, "Undo brings it back"
    shift_key(board, "k29")
    assert shows(board, "Reloaded"), all_text(board)
    board.run(1300)
    hold(board, "shift", "tempo")
    assert shows(board, "4 steps"), f"Reload returns to the saved pattern: {all_text(board)}"
    let_go(board, "tempo", "shift")
    assert played(board)[:4] == base
    return "nudge, octave, double, time division slower, faster and triplet, clear, undo, reload"


def check_mk_solo_tempo_transpose() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2"))
    hold(board, "seq")
    tap(board, "k1")
    let_go(board, "seq")
    mk_record_steps(board, ("k7", "k9"))
    tap(board, "play", 40, 0)
    board.run(300)
    board.midi_out.clear()
    board.run(500)
    assert {c for c, _n in notes(board)} == {0, 1}
    for key, channel in (("k8", 0), ("k9", 1)):  # the numbered keys 5 and 6: solo tracks 1 and 2
        hold(board, "seq", key)
        board.run(150)
        board.midi_out.clear()
        board.run(500)
        assert {c for c, _n in notes(board)} == {channel}, f"solo of track {channel + 1}"
        let_go(board, key, "seq")
    board.run(150)
    board.midi_out.clear()
    board.run(500)
    assert {c for c, _n in notes(board)} == {0, 1}, "both tracks play again once the solo key is up"
    hold(board, "tempo")
    turn(board, 20)
    let_go(board, "tempo")
    interval = clock_interval(board, 600)
    assert near(interval, 60000 / 140 / 24, 0.1), f"Tempo + 20 detents is 140 BPM: clock every {interval}"
    for _ in range(4):
        tap(board, "tempo", 60, 340)
    interval = clock_interval(board, 600)
    assert near(interval, 60000 / 150 / 24, 0.1), f"four taps 400 ms apart are 150 BPM: clock every {interval}"
    tap(board, "stop")
    hold(board, "seq")
    tap(board, "k0")
    let_go(board, "seq")
    shift_key(board, "hold")  # Transpose Hold
    board.midi_out.clear()
    tap(board, "k2")  # G3 against the track's first note F3: up two
    assert notes(board) == [], "the keys do not sound in Transpose Hold"
    first = [(c, n) for _t, c, n, v in play_from_top(board, 400) if v]
    assert {n for c, n in first if c == 0} == {55, 57}, first
    assert {n for c, n in first if c == 1} == {60, 62}, f"track 2 does not follow unless set to: {first}"
    shift_key(board, "hold")
    tap(board, "k2")
    assert notes(board) == [(0, 55)], "the keys play again after Transpose Hold"
    return "solo while held, tempo with the encoder and by tapping, Transpose Hold moves the selected track"


def check_mk_step_fields() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2"))
    before = play_from_top(board, 300)
    velocity = next(v for _t, _c, n, v in before if n == 53 and v)
    length = next(t for t, _c, n, v in before if n == 53 and not v) - before[0][0]
    hold(board, "seq")
    turn(board, 1)
    let_go(board, "seq")
    tap(board, "encoder")  # into step 1, at Velocity
    tap(board, "encoder")
    turn(board, -30)
    tap(board, "encoder")
    step_field(board, 5, 1)  # Tie
    tap(board, "back")
    tap(board, "back")
    after = play_from_top(board, 300)
    assert next(v for _t, _c, n, v in after if n == 53 and v) == velocity - 30, after
    tied = next(t for t, _c, n, v in after if n == 53 and not v) - after[0][0]
    assert near(length, 62.5, 4) and near(tied, 125, 4), f"a tied step lasts until the next: {length} then {tied}"
    hold(board, "seq")
    turn(board, 1)
    tap(board, "k12")  # Seq + the numbered key 9: page 1, at the same place: step 1
    let_go(board, "seq")
    tap(board, "encoder")
    step_field(board, 5, -1)
    step_field(board, 4, 1)  # Condition: 1 of 2
    tap(board, "back")
    tap(board, "back")
    assert played(board, 1040)[:6] == [53, 55, 55, 53, 55, 55], "a 1 of 2 step plays every other pass"
    hold(board, "shift", "tempo")
    turn(board, 18)
    assert shows(board, "20 steps"), all_text(board)
    let_go(board, "tempo", "shift")
    hold(board, "seq")
    turn(board, 1)
    turn(board, 1)  # Seq + turn with the page open: the second page of 16
    let_go(board, "seq")
    assert "T1 Step 17" in small_text(board), small_text(board)
    turn(board, 2)
    tap(board, "encoder")
    tap(board, "k7")
    tap(board, "back")
    tap(board, "back")
    notes = [(t, n) for t, _c, n, v in play_from_top(board, 2450) if v]
    late = [(t - notes[0][0], n) for t, n in notes if n == 60]  # from step 1: Play itself takes some milliseconds
    assert len(late) == 1 and near(late[0][0], 18 * 125, 3), f"step 19 of 20 plays 2250 ms after step 1: {late}"
    return "a step's velocity, tie and condition, and a step on the second page of a 20-step track"


def check_mk_track_menu() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    hold(board, "seq")
    tap(board, "encoder")
    let_go(board, "seq")
    menu_set(board, "Channel", 4)
    menu_set(board, "Shift", 7)
    menu_set(board, "Length", -1)
    events = play_from_top(board, 800)
    assert {c for _t, c, _n, _v in events} == {4}, "Channel 5"
    assert [n for _t, _c, n, v in events if v][:6] == [60, 62, 64] * 2, "three steps, seven semitones up"
    menu_set(board, "Swing", 25)
    menu_set(board, "Gate", 8)
    menu_set(board, "Length", 1)
    events = play_from_top(board, 800)
    starts = [t for t, _c, _n, v in events if v]
    gaps = [b - a for a, b in itertools.pairwise(starts)][:4]
    assert all(near(g, want, 4) for g, want in zip(gaps, [187.5, 62.5] * 2, strict=True)), f"75 % swing: {gaps}"
    held = next(t for t, _c, n, v in events if n == 60 and not v) - starts[0]
    assert near(held, 0.9 * 187.5, 6) or near(held, 0.9 * 125, 6), f"90 % gate: the first note lasts {held}"
    menu_set(board, "Follows transpose", 1)
    tap(board, "back")
    hold(board, "seq")
    tap(board, "k1")
    let_go(board, "seq")
    mk_record_steps(board, ("k7",))
    shift_key(board, "hold")
    tap(board, "k9")  # up two, for track 2 and whoever follows
    first = [(c, n) for _t, c, n, v in play_from_top(board, 300) if v]
    assert first[:2] == [(4, 62), (1, 62)] or first[:2] == [(1, 62), (4, 62)], f"track 1 follows track 2: {first}"
    return "track settings: channel, shift, length, swing, gate, follows transpose"


def check_mk_global_menu() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4"))
    tap(board, "encoder")
    menu_set(board, "Overdub", 1)
    menu_set(board, "Home channel", 9)
    menu_set(board, "Keys", -1)
    hold(board, "shift", "stop")  # a held layer over the open page
    assert shows(board, "MIDI Channel") or shows(board, "Channel"), all_text(board)
    tap(board, "k14")  # the numbered key 11
    let_go(board, "stop", "shift")
    assert shows(board, "Global Settings"), f"the page is back when the layer is let go: {all_text(board)}"
    tap(board, "back")
    board.midi_out.clear()
    tap(board, "k12")
    assert notes(board) == [(10, 65)], "Keys: Home, on the channel picked over the page"
    mk_record_steps(board, ("k7",))  # overdub: only the first step is replaced
    assert played(board)[:3] == [60, 55, 57], "Overdub keeps the rest of the track"
    save_pattern(board)
    shift_key(board, "k5")  # pattern 2, at 140 BPM
    hold(board, "tempo")
    turn(board, 20)
    let_go(board, "tempo")
    mk_record_steps(board, ("k9",))
    save_pattern(board)
    shift_key(board, "k4")
    tap(board, "play", 40, 0)
    shift_key(board, "k5")
    board.run(2100)  # the new pattern takes over at the next bar
    interval = clock_interval(board, 400)
    tap(board, "stop")
    assert near(interval, 20.83, 0.1), f"Tempo on change, When stopped: a running tempo stays, got {interval}"
    tap(board, "encoder")
    menu_set(board, "Tempo on change", 1)
    tap(board, "back")
    shift_key(board, "k4")
    tap(board, "play", 40, 0)
    shift_key(board, "k5")
    board.run(2100)  # the new pattern takes over at the next bar
    interval = clock_interval(board, 400)
    tap(board, "stop")
    assert near(interval, 60000 / 140 / 24, 0.1), f"Tempo on change, Always: the new pattern's tempo, got {interval}"
    return "overdub, keys on Home, home channel, a held layer over the page, tempo on pattern change"


# ---- MK2000: scales, chords and the arp settings ----

KEYS_FROM_C = [f"k{k}" for k in range(7, 19)]  # C4 to B4


def struck(board: emu.Board, key: str, ms: float = 60) -> list[int]:
    """The notes a key switches on while it is held for `ms`; it is let go afterwards."""
    board.midi_out.clear()
    board.press(key)
    board.run(ms)
    found = [n for _c, n in notes(board)]
    board.release(key)
    board.run(40)
    board.midi_out.clear()
    return found


def held_page(board: emu.Board, button: str) -> None:
    hold(board, button)
    tap(board, "encoder")
    let_go(board, button)


def sent(board: emu.Board, ms: float = 60) -> bytes:
    """What goes out on DIN in the next `ms`, without the clock."""
    board.midi_out.clear()
    board.run(ms)
    data = bytes(b for b in board.midi_out if b < 0xF8)
    board.midi_out.clear()
    return data


def check_mk_controls() -> str:
    board = mk2000()
    board.set_touch(1, 0.75)
    data = sent(board)
    value = data[1] | data[2] << 7
    assert data[0] == 0xE0 and len(data) == 3 and near(value, 12288, 200), f"bend at three quarters: {data.hex(' ')}"
    board.set_touch(1, 1.0)
    assert sent(board) == bytes([0xE0, 0x7F, 0x7F]), "bend at the top"
    board.set_touch(1, None)
    back = sent(board, 200)
    assert len(back) % 3 == 0 and 15 <= len(back) // 3 <= 25 and back[-3:] == bytes([0xE0, 0x00, 0x40]), back.hex(" ")
    values = [back[i + 1] | back[i + 2] << 7 for i in range(0, len(back), 3)]
    assert values == sorted(values, reverse=True), "let go: back to the centre in steps, as stock"
    board.set_touch(0, 1.0)
    assert sent(board) == bytes([0xB0, 1, 0x7F]), "mod strip at the top: CC 1"
    assert board.outputs()["mod2"] == 1545, f"and Mod 2, on stock's scale: {board.outputs()}"
    board.set_touch(0, None)
    assert sent(board) == b"", "the mod strip stays where it was left"
    board.adc[1] = 4095
    assert sent(board) == bytes([0xB0, 64, 127]), "pedal down: sustain"
    board.adc[1] = 0
    assert sent(board) == bytes([0xB0, 64, 0]), "pedal up"
    board.adc[0] = 3000
    assert sent(board, 100) == b"", "pressure with no key down sends nothing"
    board.adc[0] = 0
    board.run(200)
    board.press("k7")
    data = sent(board)
    out = board.outputs()
    assert data == bytes([0x90, 60, data[2]]) and out["gate_pin"] == 1 and out["pitch"] == pitch(60), (
        data.hex(" "),
        out,
    )
    assert out["mod1"] == data[2] * 1545 // 127, f"the keys on track 1's channel play on CV, velocity on Mod 1: {out}"
    board.adc[0] = 1200
    assert sent(board) == bytes([0xD0, 63]), "half pressure"
    board.adc[0] = 4095
    assert sent(board) == bytes([0xD0, 127]), "full pressure"
    board.adc[0] = 0
    assert sent(board) == bytes([0xD0, 0])
    board.release("k7")
    board.run(60)
    assert board.outputs()["gate_pin"] == 0, "gate down with the key"
    hold(board, "shift", "stop")  # the keys to home channel 9: controls follow, CV does not
    tap(board, "k12")
    let_go(board, "stop", "shift")
    board.set_touch(0, 0.0)
    assert sent(board) == bytes([0xB8, 1, 0]), "the controls go where the keys go"
    board.press("k7")
    board.run(60)
    assert board.outputs()["gate_pin"] == 0, "keys on another channel leave CV alone"
    board.release("k7")
    board.set_touch(0, None)
    shift_key(board, "stop")  # back to Track
    board.run(100)

    # recording: four steps, then the mod strip moved during steps 2 and 4 of a live pass
    def cc1(ms: int) -> list[tuple[int, int]]:
        """(step, value) of each CC 1 while playing from the top for `ms`."""
        found, seen = [], 0
        board.midi_out.clear()
        tap(board, "play", 40, 0)
        start = board.us / 1000
        for _ in range(ms):
            board.run(1)
            data = bytes(b for b in board.midi_out if b < 0xF8)
            for i in range(seen, len(data) - 2, 3):
                if data[i] == 0xB0 and data[i + 1] == 1:
                    found.append(
                        (round((board.us / 1000 - start + 40) / 125), data[i + 2])
                    )  # Play went down 40 ms before
            seen = len(data) - len(data) % 3
        tap(board, "stop")
        return found

    mk_record_steps(board, ("k7", "k9", "k11", "k12"))
    shift_key(board, "record")  # overdub, so a note would not clear the track
    tap(board, "play", 40, 0)
    tap(board, "record", 40, 0)
    board.run(500 + 125 + 30 - 80)  # into step 2 of the second pass
    board.set_touch(0, 1.0)
    board.run(250)  # step 4
    board.set_touch(0, 0.5)
    board.run(100)
    board.set_touch(0, None)
    tap(board, "record")
    tap(board, "stop")
    assert "*" in all_text(board), "recording a controller marks the pattern unsaved"
    played_back = cc1(520)
    assert played_back == [(1, 127), (3, 63)], f"the strip plays back from the steps it was moved in: {played_back}"
    notes_back = played(board)[:4]
    assert notes_back == [60, 62, 64, 65], f"the notes are untouched: {notes_back}"
    hold(board, "seq")
    tap(board, "encoder")
    let_go(board, "seq")
    menu_to(board, "Clear automation")
    tap(board, "encoder")
    tap(board, "encoder")  # All
    tap(board, "back")
    assert shows(board, "Autom Cleared"), all_text(board)
    assert cc1(520) == [], "Clear automation takes it off the track"
    shift_key(board, "k31")  # Undo
    assert cc1(520) == [(1, 127), (3, 63)], "and Undo brings it back"
    tap(board, "encoder")
    menu_set(board, "Rec Autom", -1)
    menu_set(board, "Aft Sensitivity", -2)  # Off
    tap(board, "back")
    tap(board, "play", 40, 0)
    tap(board, "record", 40, 0)
    board.run(100)
    board.set_touch(0, 0.25)
    board.run(100)
    board.set_touch(0, None)
    tap(board, "record")
    tap(board, "stop")
    assert cc1(520) == [(1, 127), (3, 63)], "Rec Autom Off: the strip plays but is not recorded"
    board.press("k7")
    board.adc[0] = 4095
    assert 0xD0 not in sent(board), "Aft Sensitivity Off"
    return "strips, pedal, aftertouch, CV from the keys, controller recording, Clear automation, Rec Autom"


def check_mk_mutate() -> str:
    board = mk2000()
    tap(board, "mutate")
    assert shows(board, "Track is empty"), all_text(board)
    board.run(1300)
    original = [60, 62, 64, 65, 67, 69, 71, 72]
    mk_record_steps(board, ("k7", "k9", "k11", "k12", "k14", "k16", "k18", "k19"))
    assert played(board, 1040)[:8] == original
    seen = []
    for _ in range(12):  # enough presses to tell variations of the original from a chain of variations
        tap(board, "mutate")
        assert shows(board, "Track Mutated"), all_text(board)
        variation = played(board, 1040)[:8]
        assert len(variation) == 8 and variation != original, f"eight steps still, and not the original: {variation}"
        assert {n % 12 for n in variation} <= {n % 12 for n in original}, f"only the track's notes: {variation}"
        seen.append(tuple(variation))
        board.run(37)
    assert len(set(seen)) >= 3, f"every press is a new variation: {seen}"
    kept = sum(a == b for v in seen for a, b in zip(v, original, strict=True))
    # From the original each press keeps about 2.2 of 8 steps; chained, it drifts toward none. Over 12
    # presses 18 kept passes 98% of seeds for the first and 0.7% for the second (host-measured).
    assert kept >= 18, f"variations of the original, not of each other: steps stay ({kept} of 96)"
    shift_key(board, "mutate")
    assert shows(board, "Mutate Reset"), all_text(board)
    assert played(board, 1040)[:8] == original, "Shift + Mutate: the track as it was"
    board.run(1300)
    hold(board, "mutate")  # held: the helix, turning, and the light going round the colours
    board.run(300)
    first, light = board.oled.render(), board.leds[1][6]
    seen = [c for c in all_text(board) if c.isalnum() and c not in "lI1"]  # straight strokes read as l
    assert not seen and sum(first.count(c) for c in "▀▄█") > 150, (
        f"a drawing and no text while Mutate is held: {all_text(board)!r}\n{first}"
    )
    board.run(300)
    assert board.oled.render() != first and board.leds[1][6] != light, "it moves, and so does the colour"
    assert "▄" * 20 in board.oled.render().splitlines()[-1], "the line along the bottom has grown"
    let_go(board, "mutate")
    assert shows(board, "Track Mutated"), all_text(board)
    tap(board, "play", 40, 0)  # while it plays
    board.run(300)
    tap(board, "mutate")
    board.run(800)
    tap(board, "stop")
    assert balanced(bytes(board.midi_out)), "mutating a running track leaves nothing sounding"
    variation = played(board, 1040)[:8]
    save_pattern(board)
    board.run(1300)
    shift_key(board, "mutate")
    assert not shows(board, "Mutate Reset") and played(board, 1040)[:8] == variation, (
        "saved: the variation is the pattern"
    )
    return "new variations of the original on every press, the helix while held, reset, while playing, kept by a save"


def check_mk_cv() -> str:
    """The numbers are the ones stock 1.0.2 put on the same outputs with the same settings."""
    board = mk2000()

    def pitches() -> list[int]:
        found = []
        for key in ("k0", "k7", "k19", "k31"):  # notes 53, 60, 72, 84
            board.press(key)
            board.run(40)
            found.append(board.outputs()["pitch"])
            board.release(key)
            board.run(40)
        return found

    def alike(got: list[int], want: list[int], tolerance: int) -> bool:
        return all(near(g, w, tolerance) for g, w in zip(got, want, strict=True))

    def second_key() -> list[tuple[int, int]]:
        """(gate, pitch) each millisecond after a second key goes down with the first held."""
        board.press("k7")
        board.run(80)
        board.press("k9")
        trace = []
        for _ in range(70):
            board.run(1)
            out = board.outputs()
            trace.append((out["gate_pin"], out["pitch"]))
        board.release("k7")
        board.release("k9")
        board.run(60)
        return trace

    def cv_page() -> None:
        tap(board, "encoder")
        menu_to(board, "CV Settings")
        tap(board, "encoder")

    def leave() -> None:
        tap(board, "back")
        assert shows(board, "Global Settings") and shows(board, "CV Settings"), (
            f"Back goes up a level: {all_text(board)}"
        )
        tap(board, "back")

    assert alike(pitches(), [9284, 13106, 19660, 26214], 2), "volts per octave from C1, as shipped"
    cv_page()
    assert shows(board, "Pitch Format"), all_text(board)
    menu_set(board, "Pitch Ref", -3)
    leave()
    assert alike(pitches(), [28944, 32768, 39320, 45874], 2), "Pitch Ref C-2"
    cv_page()
    menu_set(board, "Pitch Ref", 5)
    leave()
    assert alike(pitches(), [0, 0, 6552, 13106], 2), "Pitch Ref C3: notes below it sit at the bottom"
    cv_page()
    menu_set(board, "Pitch Format", 1)
    leave()
    assert alike(pitches(), [4372, 6552, 13106, 26214], 12), f"hertz per volt from C3: {pitches()}"
    cv_page()
    menu_set(board, "Pitch Ref", -2)
    leave()
    assert alike(pitches(), [17494, 26214, 52428, 65535], 24), f"hertz per volt from C1: {pitches()}"
    cv_page()
    menu_set(board, "Pitch Format", -1)
    leave()
    board.press("k7")
    board.set_touch(1, 1.0)
    board.run(80)
    assert near(board.outputs()["pitch"], 14198, 3), "the Bend strip at the top: two semitones as shipped"
    board.set_touch(1, 0.0)
    board.run(80)
    assert near(board.outputs()["pitch"], 12014, 3), "and two down at the bottom"
    board.set_touch(1, None)
    board.run(250)
    assert near(board.outputs()["pitch"], 13106, 2), "back in the centre"
    cv_page()
    menu_set(board, "Pitch Bend Range", 10)
    leave()
    board.set_touch(1, 1.0)
    board.run(80)
    assert near(board.outputs()["pitch"], 19658, 6), f"Pitch Bend Range 12: {board.outputs()['pitch']}"
    board.set_touch(1, None)
    board.release("k7")
    board.run(250)

    legato = second_key()
    assert {g for g, _p in legato} == {1} and all(near(p, 14198, 2) for _g, p in legato[12:]), (
        "Legato: the gate stays up"
    )
    cv_page()
    menu_set(board, "Gate Retrig", -1)
    leave()
    mono = [g for g, _p in second_key()]
    assert 1 <= mono.count(0) <= 4 and mono[-1] == 1, f"Mono: the gate drops for about 2 ms: {mono[:20]}"
    cv_page()
    menu_set(board, "Gate Retrig", 2)
    leave()
    slide = second_key()
    steps = sorted({p for _g, p in slide})
    assert {g for g, _p in slide} == {1} and len(steps) > 10 and near(steps[0], 13106, 2), (
        "Legato Slide: the pitch glides"
    )
    assert near(slide[-1][1], 14198, 2) and near(slide[18][1], 13840, 150), f"about as fast as stock: {slide[18]}"

    cv_page()
    menu_set(board, "Mod 1 Source", 4)
    assert shows(board, "Pulse"), all_text(board)
    menu_set(board, "Mod 2 Max Volt", 5)
    menu_set(board, "Gate Format", 1)
    leave()
    assert board.outputs()["gate_format"] == 2, "V-trig 12V"
    board.press("k7")
    board.run(12)
    high = board.outputs()["mod1"]
    board.run(30)
    assert (high, board.outputs()["mod1"]) == (1545, 0), "Pulse: full for a moment at each note"
    board.release("k7")
    board.set_touch(0, 0.5)
    board.run(60)
    assert near(board.outputs()["mod2"], 1545, 20), (
        f"Mod 2 at 10 V: half way is what the top was at 5 V: {board.outputs()}"
    )
    board.set_touch(0, None)
    cv_page()
    menu_set(board, "Mod 1 Source", -1)
    leave()
    seen = set()
    for _ in range(6):
        board.press("k7")
        board.run(30 + len(seen))
        seen.add(board.outputs()["mod1"])
        board.release("k7")
        board.run(30)
    assert len(seen) >= 4 and max(seen) <= 1545, f"Random: another level at every note: {seen}"
    cv_page()  # Wheel Vibrato: a sine on the pitch output, as stock: 12 st either way at 1 Hz, nothing in MIDI
    menu_set(board, "Wheel Vibrato", 24)
    assert shows(board, "l2.0 st"), all_text(board)
    leave()
    board.press("k7")
    board.set_touch(0, 1.0)
    board.run(100)
    board.midi_out.clear()
    wave = []
    for _ in range(220):
        board.run(10)
        wave.append(board.outputs()["pitch"])
    low, high = min(wave), max(wave)
    middle = (low + high) / 2
    crossings = [i for i in range(1, len(wave)) if (wave[i - 1] < middle) != (wave[i] < middle)]
    period = (crossings[-1] - crossings[0]) * 10 * 2 / (len(crossings) - 1)
    assert near(high - low, 13090, 400) and near(middle, 13106, 150), f"12 st either way of the note: {low} to {high}"
    assert near(period, 1000, 30), f"1 Hz: {period} ms"
    assert not [b for b in board.midi_out if b & 0xF0 == 0xE0], "the vibrato is on the CV output only"
    board.set_touch(0, 0.0)
    board.run(100)
    assert near(board.outputs()["pitch"], 13106, 2), "the strip at the bottom: no vibrato"
    board.set_touch(0, None)
    board.release("k7")
    board.run(2500)  # the settings are written
    again = mk2000(flash=bytes(board.flash.mem))
    assert again.outputs()["gate_format"] == 2, "the CV settings come back after a restart"
    return "pitch format and reference, bend range, gate retrig and format, mod sources and range, kept over a restart"


def check_mk_shared_notes() -> str:
    board = mk2000()
    mk_record_steps(board, ("k7",))  # one step: C4 on, 62 ms, off, 62 ms, on ...
    tap(board, "play", 40, 0)
    board.run(300)
    board.midi_out.clear()
    events: list[tuple[float, bool]] = []  # (ms, on) of every C4 message
    seen = 0

    def watch(ms: int) -> None:
        nonlocal seen
        for _ in range(ms):
            board.run(1)
            data = bytes(b for b in board.midi_out if b < 0xF8)
            for i in range(seen, len(data) - 2, 3):
                if data[i + 1] == 60:
                    events.append((board.us / 1000, data[i] & 0xF0 == 0x90 and data[i + 2] > 0))
            seen = len(data) - len(data) % 3

    watch(20)
    board.press("k7")  # the key holds the note the track keeps playing, on the same channel
    watch(500)
    held = list(events)
    board.release("k7")
    watch(300)
    tap(board, "stop")
    watch(100)
    silent = [later[0] - off[0] for off, later in itertools.pairwise(held) if not off[1]]
    # an off and the on after it are sent together; watched a millisecond at a time they can fall either side of a tick
    assert len(held) >= 8 and all(gap < 2 for gap in silent), f"the held note never goes quiet: {held}"
    assert held[-1][1], "and is on when the key is let go"
    count = 0
    for _t, on in events:
        count = 1 if on else 0
    assert count == 0, "everything has ended after the key is up and Stop"
    after = [on for t, on in events if t > held[-1][0]]
    assert after.count(False) >= 2, "once the key is up the track's own note offs go out again"

    # the step page: Hold makes the step a rest
    mk_record_steps(board, ("k7", "k9", "k11"))
    hold(board, "seq")
    turn(board, 1)
    let_go(board, "seq")
    turn(board, 1)  # step 2
    assert "T1 Step 2" in small_text(board) and "Hold: rest" in small_text(board), small_text(board)
    tap(board, "hold")
    assert shows(board, "Rest") and "click: edit" in small_text(board), all_text(board)
    tap(board, "back")
    assert played(board, 760)[:4] == [60, 64, 60, 64], "the step is a rest; the track keeps its length"
    shift_key(board, "k31")  # Undo
    assert played(board, 760)[:3] == [60, 62, 64], "Undo brings the step back"
    return "a note held by a key and a track ends with its last holder; Hold clears a step on the step page"


def check_mk_arp_to_seq() -> str:
    board = mk2000()
    shift_key(board, "arp")
    assert shows(board, "Arp is empty"), all_text(board)
    board.run(1300)
    tap(board, "arp")
    for key in ("k11", "k7", "k14"):  # E4, C4, G4
        board.press(key)
        board.run(20)
    board.run(300)
    shift_key(board, "arp")  # the legend under Arp: To Seq
    assert shows(board, "Arp To Seq"), all_text(board)
    for key in ("k11", "k7", "k14"):
        board.release(key)
    board.run(100)
    tap(board, "arp")  # the arp off: what plays now is the track
    board.run(1300)
    assert played(board, 1000)[:7] == [60, 64, 67, 60, 64, 67, 60], "the track plays what the arp did: Up, three steps"
    shift_key(board, "k31")  # Undo
    assert played(board, 600) == [], "Undo: the empty track again"
    return "Shift + Arp writes the arp's pattern into the selected track, and Undo takes it back"


def check_mk_step_list() -> str:
    board = mk2000()
    mk_record_steps(board, ("k7", "k9", "k11"))  # C4 D4 E4: three steps
    hold(board, "seq")
    turn(board, 1)
    let_go(board, "seq")
    board.run(400)  # past the tap time: letting go of Seq must not switch the tracks off
    board.midi_out.clear()
    tap(board, "k14")  # a key in the list: its note goes on the step, and sounds
    assert notes(board) == [(0, 67)] and shows(board, "G4"), f"the key replaces step 1's note: {all_text(board)}"
    assert "T1 Step 1" in small_text(board), "and the page stays on the step"
    board.press("k7")  # two keys held together: a chord
    board.run(40)
    board.press("k11")
    board.run(40)
    board.release("k7")
    board.release("k11")
    board.run(60)
    assert shows(board, "C4 E4"), all_text(board)
    turn(board, 6)  # on past the end of the three-step track
    assert "T1 Step 7" in small_text(board) and "past end" in small_text(board), small_text(board)
    tap(board, "k19")
    assert shows(board, "C5"), all_text(board)
    turn(board, -4)  # back to step 3
    hold(board, "seq")
    tap(board, "k12")  # Seq + numbered key 9: page 1 of 16 steps, the same place on it
    assert "T1 Step 3" in small_text(board), small_text(board)
    turn(board, 1)  # Seq + turn: a page of 16 on
    assert "T1 Step 19" in small_text(board) and "past end" in small_text(board), small_text(board)
    tap(board, "k1")  # Seq + bank key 2: track 2, as everywhere
    assert "T2 Step 19" in small_text(board), small_text(board)
    tap(board, "k0")
    turn(board, -1)
    hold(board, "shift")  # Shift is Shift here too, with Seq still down: Clear makes the step a rest
    tap(board, "k30")
    let_go(board, "shift")
    assert "T1 Step 3" in small_text(board) and shows(board, "Rest"), all_text(board)
    tap(board, "encoder")  # Seq + click: the track's settings, as everywhere
    assert "T1 Settings" in small_text(board), small_text(board)
    let_go(board, "seq")
    tap(board, "back")
    if "T1 Settings" in small_text(board) or "Step" in small_text(board):
        tap(board, "back")
    hold(board, "seq")  # back to step 3, which takes its note again with Seq let go
    turn(board, 1)
    let_go(board, "seq")
    turn(board, 2)
    tap(board, "k11")
    assert "T1 Step 3" in small_text(board) and shows(board, "E4"), all_text(board)
    tap(board, "back")
    first = [n for _t, _c, n, v in play_from_top(board, 800) if v]
    assert first[:5] == [60, 64, 62, 64, 72], f"a note past the end lengthens the track to its bar: it plays: {first}"
    hold(board, "shift", "tempo")
    assert shows(board, "1 bar"), all_text(board)
    let_go(board, "tempo", "shift")
    tap(board, "seq")  # a tap still switches the tracks off
    assert played(board, 400) == [], "Seq tapped: tracks off"
    assert "Seq off" in all_text(board), f"and Home says so: {all_text(board)}"
    tap(board, "seq")
    assert "Seq off" not in all_text(board), all_text(board)
    return "keys enter notes in the step list, Seq + key goes to a step, steps past the length are edited and wait"


def check_mk_spice() -> str:
    board = mk2000()
    mk_record_steps(board, ("k7", "k9", "k11", "k12", "k14", "k16", "k18", "k19"))

    def one_pass() -> list[tuple[int, float]]:
        """(velocity, gate in ms) of the eight steps of a pass from the top."""
        events, on, out = play_from_top(board, 1040), {}, []
        for t, _c, n, v in events:
            if v:
                on[n] = (t, v)
            elif n in on:
                start, velocity = on.pop(n)
                out.append((start, velocity, t - start))
        return [(v, g) for s, v, g in sorted(out)[:8] if s < 990]  # one pass: 8 steps of 125 ms

    def strip(which: int, position: float) -> bytes:
        hold(board, "shift")
        board.midi_out.clear()
        board.set_touch(which, position)
        board.run(120)
        seen = all_text(board)
        board.set_touch(which, None)
        board.run(60)
        sent_ = bytes(b for b in board.midi_out if b < 0xF8)
        let_go(board, "shift")
        return seen, sent_

    plain = one_pass()
    assert len({v for v, _g in plain}) <= 3 and all(near(g, 62.5, 4) for _v, g in plain), f"before: {plain}"
    seen, out = strip(0, 1.0)
    assert "Spice l00 %" in seen and out == b"", f"Shift + Mod strip is Spice and sends nothing: {seen!r} {out.hex()}"
    spiced = one_pass()
    velocities, gates = [v for v, _g in spiced], [g for _v, g in spiced]
    assert max(velocities) - min(velocities) >= 12 and max(gates) - min(gates) >= 30, (
        f"Spice varies the steps: {spiced}"
    )
    assert 4 <= len(spiced) <= 8, f"at full Spice a step may be left out, as stock: {spiced}"
    assert all(abs(v - plain[0][0]) <= 34 for v in velocities), f"velocities by 32 at most, as stock: {velocities}"
    again = one_pass()
    assert [v for v, _g in again] == velocities, f"the same on every pass: {spiced} then {again}"
    hold(board, "shift")
    for _ in range(3):  # three quick taps on the Spice strip
        board.set_touch(0, 1.0)
        board.run(60)
        board.set_touch(0, None)
        board.run(120)
    assert shows(board, "Dice Rolled"), all_text(board)
    let_go(board, "shift")
    rolled = [v for v, _g in one_pass()]
    assert rolled != velocities, f"other amounts after the dice: {rolled}"
    seen, out = strip(1, 0.0)
    assert "Gate l0 %" in seen and out == b"", f"Shift + Bend strip is Gate: {seen!r} {out.hex()}"
    seen, _out = strip(0, 0.0)
    assert "Spice 0 %" in seen, seen
    short = one_pass()
    assert all(near(g, 12.5, 6) for _v, g in short) and [v for v, _g in short] == [v for v, _g in plain], (
        f"gate 10 %: {short}"
    )
    board.set_touch(0, 0.5)  # without Shift the strips are Mod and Bend again
    assert sent(board) == bytes([0xB0, 1, 0x3F]), "the Mod strip without Shift still sends CC 1"
    board.set_touch(0, None)
    hold(board, "seq")
    tap(board, "encoder")
    let_go(board, "seq")
    menu_set(board, "Spice", 10)
    tap(board, "back")
    assert len({v for v, _g in one_pass()}) > 3, "Spice in track settings"
    return "Shift + strips set Gate and Spice and send nothing, Spice varies each step the same every pass, three taps roll the dice"


def stock_file_system(files: dict[str, bytes], churn: bool = False) -> bytes:
    """A flash image with a stock-like file system at 0x60000 holding `files`. With `churn`, files
    are also created, rewritten and deleted around them, as a unit's history would have done."""
    from littlefs import LittleFS  # needs: uv run --with littlefs-python

    fs = LittleFS(block_size=0x1000, block_count=32, read_size=0x80, prog_size=0x80, cache_size=0x80, lookahead_size=0x20, name_max=0x20)  # fmt: skip

    def write(name: str, data: bytes) -> None:
        with fs.open(name, "wb") as f:
            f.write(data)

    write("boot_count", bytes(4))
    fs.mkdir("calib")
    if churn:
        write("calib/aft_factory", bytes(range(24)))
        write("calib/a_first", b"gone soon")
    for name, data in files.items():
        if churn:
            write(name, bytes(16))  # an earlier calibration, overwritten below
        write(name, data)
    if churn:
        fs.remove("calib/a_first")  # the entries after it move down a place
        write("calib/zz_later", bytes(40))
        for count in range(1, 6):
            write("boot_count", count.to_bytes(4, "little"))
    image = bytearray(b"\xff" * emu.NorFlash.SIZE)
    image[0x60000:0x80000] = fs.context.buffer
    return bytes(image)


def check_mk_calibration() -> str:
    numbers = {
        "calib/pitch": (0, -20, 65535, 65553),
        "calib/mod1": (0, -41, 65535, 66008),
        "calib/mod2": (0, -53, 65535, 65805),
    }
    files = {name: struct.pack("<4i", *values) for name, values in numbers.items()}

    def outputs(flash: bytes | None) -> tuple[int, int, int, str]:
        board = mk2000(flash=flash) if flash else mk2000()
        board.press("k7")
        board.set_touch(0, 1.0)
        board.run(80)
        out = board.outputs()
        sent_ = bytes(b for b in board.midi_out if b < 0xF8)
        velocity = next(sent_[i + 2] for i in range(0, len(sent_) - 2, 3) if sent_[i] & 0xF0 == 0x90)
        board.release("k7")
        board.set_touch(0, None)
        tap(board, "encoder")
        menu_to(board, "About")
        tap(board, "encoder")
        return out["pitch"], out["mod1"], out["mod2"], velocity, small_text(board)

    pitch_, mod1, mod2, velocity, about = outputs(None)
    assert (pitch_, mod2) == (13107, 1545) and "CV: no calib" in about, f"no files: as before: {pitch_} {mod2} {about}"
    for churn in (False, True):
        pitch_, mod1, mod2, velocity, about = outputs(stock_file_system(files, churn))
        want_mod1 = (-41 + (velocity * 1545 // 127 << 4) * (66008 + 41) // 65535) >> 4
        assert near(pitch_, 13093, 1), f"pitch corrected as the stock firmware does on this file (13093): {pitch_}"
        assert near(mod2, 1549, 1) and near(mod1, want_mod1, 1), f"mod outputs corrected: {mod1} {mod2}"
        assert "CV: calibrated" in about, about
    off = dict(files)
    off["calib/pitch"] = struct.pack("<4i", 0, 30000, 65535, 65535)  # not a calibration: left out
    del off["calib/mod1"]
    pitch_, mod1, mod2, velocity, about = outputs(stock_file_system(off))
    assert pitch_ == 13107 and near(mod2, 1549, 1) and mod1 == velocity * 1545 // 127, (
        f"only mod 2 usable: {pitch_} {mod1} {mod2}"
    )
    assert "CV: partly" in about, about
    return "the unit's calibration files are found in the stock file system and applied as stock applies them"


def check_mk_scale() -> str:
    board = mk2000()
    shift_key(board, "chord")
    assert shows(board, "Scale") and shows(board, "Global Scale"), all_text(board)
    menu_set(board, "Global Scale", 2)
    tap(board, "back")
    minor = [struck(board, key) for key in KEYS_FROM_C]
    assert minor == [[60 + n] for n in (0, 0, 2, 3, 3, 5, 5, 7, 8, 8, 10, 10)], f"C minor, as stock plays it: {minor}"
    assert "C Min" in small_text(board), f"the scale is on the home screen: {small_text(board)}"
    shift_key(board, "chord")
    menu_set(board, "Global Root", 2)
    tap(board, "back")
    d_minor = [struck(board, key) for key in ("k8", "k10", "k11", "k15")]  # C#, D#, E, G#
    assert d_minor == [[60], [62], [64], [67]], f"D minor: {d_minor}"
    shift_key(board, "chord")
    menu_set(board, "Pattern Scale", 1)  # from Global to Major, root C
    tap(board, "back")
    assert [struck(board, key) for key in ("k8", "k10", "k13")] == [[60], [62], [65]], "the pattern's scale wins"
    assert "C Maj" in small_text(board), small_text(board)
    shift_key(board, "chord")
    menu_set(board, "Pattern Root", 7)
    menu_set(board, "Pattern Scale", 10)  # Pentatonic Minor on G: G A# C D F
    tap(board, "back")
    penta = [struck(board, key)[0] for key in KEYS_FROM_C]
    assert penta == [60, 60, 62, 62, 65, 65, 65, 67, 67, 70, 70, 70], f"G minor pentatonic: {penta}"
    mk_record_steps(board, ("k8", "k11"))  # what is recorded is what sounded
    assert played(board)[:2] == [60, 65], "recording takes the fitted notes"
    save_pattern(board)
    shift_key(board, "chord")
    menu_set(board, "Pattern Scale", -20)  # Off
    tap(board, "back")
    assert struck(board, "k8") == [61], "Pattern Scale Off: every key, whatever the global scale"
    shift_key(board, "k29")  # Reload
    board.run(200)
    assert struck(board, "k8") == [60], "the scale is saved with the pattern"
    tap(board, "arp")
    board.midi_out.clear()
    for key in ("k7", "k8", "k11"):  # C, C#, E: fitted to C, C, F
        board.press(key)
        board.run(20)
    board.run(700)
    arp = {n for _c, n in notes(board)}
    assert arp == {60, 65}, f"the arp plays the fitted notes: {arp}"
    return "global and pattern scale and root on the keys, recording and the arp; saved with the pattern"


def check_mk_user_scale() -> str:
    board = mk2000()
    shift_key(board, "chord")
    menu_to(board, "Pattern Scale")
    tap(board, "encoder")
    turn(board, 20)  # to the end of the list: User
    assert shows(board, "User") and "keys: in, out" in small_text(board), all_text(board)
    board.midi_out.clear()
    for key in ("k9", "k11", "k7"):  # D and E out; C is the root and stays
        tap(board, key)
    assert notes(board) == [], "the keys edit the scale here and do not play"
    tap(board, "encoder")
    tap(board, "back")
    played_ = [struck(board, key)[0] - 60 for key in KEYS_FROM_C]
    assert played_ == [0, 1, 1, 3, 3, 5, 6, 7, 8, 9, 10, 11], f"D and E taken out, as stock plays it: {played_}"
    assert "C Usr" in small_text(board), small_text(board)
    save_pattern(board)
    shift_key(board, "chord")
    menu_to(board, "Pattern Scale")
    tap(board, "encoder")
    tap(board, "k9")  # D back in
    tap(board, "encoder")
    menu_set(board, "Pattern Root", 2)  # on D: its notes move up two
    tap(board, "back")
    on_d = [struck(board, key)[0] - 60 for key in KEYS_FROM_C]
    assert on_d == [0, 1, 2, 3, 4, 5, 5, 7, 8, 9, 10, 11], f"only E taken out, counted from D: F# goes: {on_d}"
    shift_key(board, "k29")  # Reload
    board.run(200)
    again = [struck(board, key)[0] - 60 for key in KEYS_FROM_C]
    assert again == played_, f"the user scale is saved with the pattern: {again}"
    return "the keys put notes in and out of the pattern's user scale, the root stays, saved with the pattern"


def check_mk_chord() -> str:
    board = mk2000()
    tap(board, "chord")
    assert shows(board, "Chord On"), all_text(board)
    assert struck(board, "k7") == [60], "the user chord starts empty: the key alone, as stock"
    hold(board, "chord")
    assert shows(board, "User"), all_text(board)
    turn(board, 3)
    assert shows(board, "Maj"), all_text(board)
    let_go(board, "chord")
    board.midi_out.clear()
    board.press("k7")
    board.run(60)
    board.release("k7")
    board.run(60)
    data = bytes(board.midi_out)
    assert [n for _c, n in notes(board)] == [60, 64, 67] and balanced(data) and data.count(0x80) == 3, data.hex()
    # two keys sharing a pitch: C major and E minor both hold E and G
    held_page(board, "chord")
    assert shows(board, "Chord") and shows(board, "Preset"), all_text(board)
    menu_set(board, "Preset", 1)  # min
    tap(board, "back")
    board.press("k11")
    board.run(60)
    board.midi_out.clear()
    held_page(board, "chord")
    menu_set(board, "Preset", -1)
    tap(board, "back")
    board.press("k7")
    board.run(60)
    board.release("k7")
    board.run(60)
    data = bytes(b for b in board.midi_out if b < 0xF8)
    state: dict[int, bool] = {}
    for i in range(0, len(data) - 2, 3):
        state[data[i + 1]] = data[i] & 0xF0 == 0x90
    assert state == {60: False, 64: True, 67: True}, f"E and G stay on for the key still down: {state}"
    board.release("k11")
    board.run(60)
    data = bytes(b for b in board.midi_out if b < 0xF8)
    for i in range(0, len(data) - 2, 3):
        state[data[i + 1]] = data[i] & 0xF0 == 0x90
    assert not any(state.values()), f"everything ends with the last key: {state}"
    board.midi_out.clear()
    # strum
    held_page(board, "chord")
    menu_set(board, "Strum (ms)", 10)
    menu_set(board, "Strum Type", 2)
    assert shows(board, "Down"), all_text(board)
    tap(board, "back")
    board.press("k7")
    strummed = timed_notes(board, 100)
    board.release("k7")
    board.run(60)
    assert [n for _t, n in strummed] == [67, 64, 60], strummed
    gaps = [b[0] - a[0] for a, b in itertools.pairwise(strummed)]
    assert all(near(g, 20, 3) for g in gaps), f"20 ms from note to note, as stock: {gaps}"
    board.midi_out.clear()
    board.press("k7")
    board.run(30)
    board.release("k7")
    board.run(100)
    data = bytes(board.midi_out)
    assert [n for _c, n in notes(board)] == [67, 64] and balanced(data), "a key let go mid-strum: the rest never starts"
    held_page(board, "chord")
    menu_set(board, "Strum (ms)", -40)
    menu_set(board, "Strum Type", -2)
    menu_set(board, "Voicing", 2)
    assert shows(board, "Bass -l"), all_text(board)
    tap(board, "back")
    assert struck(board, "k9") == [50, 62, 66, 69], "Bass -1: the root an octave down as well"
    held_page(board, "chord")
    menu_set(board, "Preset", 1)  # min
    menu_set(board, "Voicing", -1)
    assert shows(board, "On"), all_text(board)
    tap(board, "back")
    voiced = [struck(board, key) for key in ("k7", "k12", "k14", "k9", "k19", "k7")]
    stock_played = [[60, 63, 67], [65, 68, 60], [67, 70, 62], [62, 65, 69], [72, 75, 79], [60, 63, 67]]
    assert voiced == stock_played, f"Voicing On: each chord near the one before, as stock played them: {voiced}"
    held_page(board, "chord")
    menu_set(board, "Preset", -1)
    menu_set(board, "Voicing", -1)
    tap(board, "back")
    # the user chord, the stock way: Chord held, keys played
    hold(board, "chord")
    for key in ("k14", "k7", "k10"):
        tap(board, key)
    assert shows(board, "User Chord") and shows(board, "3 notes"), all_text(board)
    let_go(board, "chord")
    assert shows(board, "User Chord Recorded"), all_text(board)
    assert struck(board, "k9") == [62, 65, 69], "the user chord moves with the key"
    # in a scale every note of the chord is fitted, as stock does
    shift_key(board, "chord")
    menu_set(board, "Global Scale", 1)
    tap(board, "back")
    assert struck(board, "k7") == [60, 62, 67], "C minor shape in C major: Eb comes down to D"
    shift_key(board, "chord")
    menu_set(board, "Global Scale", -1)
    tap(board, "back")
    # step recording takes the chord; the arp plays over it
    mk_record_steps(board, ("k7", "k9"))
    first = [n for _t, _c, n, v in play_from_top(board, 200) if v]
    assert sorted(first[:3]) == [60, 63, 67] and sorted(first[3:6]) == [62, 65, 69], f"chords in the steps: {first}"
    tap(board, "arp")
    board.midi_out.clear()
    board.press("k7")
    board.run(700)
    arp = [n for _c, n in notes(board)]
    board.release("k7")
    board.run(200)
    assert arp[:6] == [60, 63, 67] * 2, f"the arp runs over the chord of one key: {arp}"
    tap(board, "arp")
    tap(board, "chord")
    assert shows(board, "Chord Off") and struck(board, "k7") == [60], all_text(board)
    return "presets, shared pitches, strum, voicing, user chord, chords in a scale, in steps and in the arp"


def check_mk_arp_settings() -> str:
    board = mk2000()
    tap(board, "arp")

    def arp_notes(ms: float) -> list[int]:
        board.midi_out.clear()
        for key in ("k7", "k11", "k14"):
            board.press(key)
        board.run(ms)
        found = [n for _c, n in notes(board)]
        for key in ("k7", "k11", "k14"):
            board.release(key)
        board.run(200)
        return found

    held_page(board, "arp")
    assert shows(board, "Arp Settings") and shows(board, "Arp Length"), all_text(board)
    assert shows(board, "l6 steps"), f"16 steps to begin with, as stock: {all_text(board)}"
    menu_set(board, "Arp Length", -12)
    tap(board, "back")
    four = arp_notes(1400)
    assert four[:10] == [60, 64, 67, 60, 60, 64, 67, 60, 60, 64], f"Arp Length 4, as stock plays it: {four}"
    held_page(board, "arp")
    menu_set(board, "Arp Retrigger", -1)
    tap(board, "back")
    free = arp_notes(1400)
    assert free[:10] == [60, 64, 67] * 3 + [60], f"Arp Retrigger Off: {free}"
    held_page(board, "arp")
    menu_set(board, "Mode", 1)
    menu_set(board, "Octaves", 1)
    menu_set(board, "Time Division", 3)  # 1/16 to 1/32
    tap(board, "back")
    board.midi_out.clear()
    for key in ("k7", "k11", "k14"):
        board.press(key)
    fast = timed_notes(board, 500)
    for key in ("k7", "k11", "k14"):
        board.release(key)
    board.run(200)
    assert [n for _t, n in fast][:6] == [79, 76, 72, 67, 64, 60], f"Down over two octaves: {fast}"
    gaps = [b[0] - a[0] for a, b in itertools.pairwise(fast)]
    assert all(near(g, 62.5, 3) for g in gaps), f"1/32 at 120 BPM: {gaps}"
    return "Arp Length and Retrigger as stock, and mode, octaves and time division from the page"


# ---- MK2000: sync and routing ----


def clocked(board: emu.Board, interval: float, count: int, send=None) -> list[tuple[float, int]]:
    """Send `count` clocks `interval` ms apart (MIDI clock on DIN unless `send` is given) and
    return (ms from the first clock, note) of each note on that comes out on DIN meanwhile."""
    send = send or (lambda: board.midi_in.append(0xF8))
    found, seen, start = [], 0, board.us / 1000
    board.midi_out.clear()
    for k in range(count):
        send()
        while board.us / 1000 < start + (k + 1) * interval:
            board.run(min(1.0, start + (k + 1) * interval - board.us / 1000))
            data = bytes(b for b in board.midi_out if b < 0xF8)
            for i in range(seen, len(data) - 2, 3):
                if data[i] & 0xF0 == 0x90:
                    found.append((board.us / 1000 - start, data[i + 1]))
            seen = len(data) - len(data) % 3
    return found


def ext_tempo(board: emu.Board) -> float:
    """The tempo the home screen shows for the clock it follows, or 0."""
    m = re.search(r"Ext (\d+\.\d)", small_text(board))
    return float(m[1]) if m else 0.0


def gaps(found: list[tuple[float, int]]) -> list[float]:
    return [b - a for (a, _), (b, _) in itertools.pairwise(found)]


def global_setting(board: emu.Board, name: str, detents: int) -> None:
    tap(board, "encoder")
    menu_set(board, name, detents)
    tap(board, "back")


def jack_pulse(board: emu.Board) -> None:
    board.sync(0, True)
    board.run(5)
    board.sync(0, False)


def check_mk_sync_midi() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    global_setting(board, "Clock Receive", 3)  # MIDI Din
    assert "Ext --" in small_text(board), small_text(board)
    board.midi_in.append(0xFA)
    board.midi_out.clear()
    slow = clocked(board, 60000 / 120 / 24, 96)  # four beats at 120 BPM
    shown = ext_tempo(board)
    clocks_out = bytes(board.midi_out).count(0xF8)
    fast = clocked(board, 60000 / 150 / 24, 96)
    assert [n for _t, n in slow[:5]] == [53, 55, 57, 58, 53], slow
    assert slow[0][0] < 3, f"the first step comes with the first clock: {slow[0]}"
    assert all(near(g, 125, 2) for g in gaps(slow)), gaps(slow)
    assert all(near(g, 100, 2) for g in gaps(fast)[1:]), gaps(fast)
    assert near(shown, 120, 0.15), f"the home screen shows the tempo followed: {shown}"
    assert 95 <= clocks_out <= 96, f"one clock out per clock in, none doubled: {clocks_out}"
    return f"follows DIN clock at 120 and 150 BPM: steps {gaps(slow)[1]:.1f} and {gaps(fast)[1]:.1f} ms apart"


def check_mk_sync_transport() -> str:
    board = mk2000()
    host = board.usb.host
    host.enumerate()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    global_setting(board, "Clock Receive", 2)  # USB
    interval = 60000 / 120 / 24
    host.midi_send(bytes([0xFA]))
    first = clocked(board, interval, 48, lambda: host.midi_send(bytes([0xF8])))
    assert [n for _t, n in first[:4]] == [53, 55, 57, 58], first
    host.midi_send(bytes([0xFC]))
    board.run(20)
    assert bytes(board.midi_out).count(0xFC) == 1, "Stop from USB stops and is sent on"
    stopped = clocked(board, interval, 24, lambda: host.midi_send(bytes([0xF8])))
    assert stopped == [], stopped
    host.midi_send(bytes([0xFA]))
    again = clocked(board, interval, 24, lambda: host.midi_send(bytes([0xF8])))
    assert [n for _t, n in again[:2]] == [53, 55], f"Start plays from the top: {again}"
    tap(board, "stop")
    tap(board, "play")  # Play while following: armed until the next clock
    board.midi_out.clear()
    board.run(200)
    assert notes(board) == [], "Play waits for the clock it follows"
    armed = clocked(board, interval, 12, lambda: host.midi_send(bytes([0xF8])))
    assert armed and armed[0][1] == 53 and armed[0][0] < 3, armed
    return "Start, Stop and Start again from USB; local Play waits for the next clock"


def check_mk_sync_jack() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    global_setting(board, "Clock Receive", 4)  # Sync In
    board.sync(0, False)  # a cable in the jack
    tap(board, "play")
    board.midi_out.clear()
    board.run(300)
    assert notes(board) == [], "Play waits for the first pulse"
    slow = clocked(board, 100, 12, lambda: jack_pulse(board))  # sixteenths at 150 BPM
    clocks_out = bytes(board.midi_out).count(0xF8)
    fast = clocked(board, 62.5, 12, lambda: jack_pulse(board))  # 240 BPM
    assert [n for _t, n in slow[:5]] == [53, 55, 57, 58, 53], slow
    assert all(near(g, 100, 2) for g in gaps(slow)), gaps(slow)
    assert all(near(g, 62.5, 2) for g in gaps(fast)[1:]), gaps(fast)
    assert 70 <= clocks_out <= 72, f"six MIDI clocks out per pulse: {clocks_out}"
    tap(board, "stop")
    return f"follows the sync jack, a step per pulse: {gaps(slow)[1]:.1f} and {gaps(fast)[1]:.1f} ms apart"


def check_mk_sync_auto() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    board.midi_in.append(0xFA)  # Auto: the first port to send Start or clock
    board.midi_out.clear()
    found = clocked(board, 60000 / 150 / 24, 48)
    assert near(ext_tempo(board), 150, 0.15), small_text(board)
    assert all(near(g, 100, 2) for g in gaps(found)), gaps(found)
    board.midi_in.append(0xFC)
    board.run(2500)
    assert "120.0" in small_text(board) and "Ext" not in small_text(board), small_text(board)
    tap(board, "play", 40, 0)
    board.midi_out.clear()
    board.run(1000)
    assert len(notes(board)) == 8, "back on its own clock once the clock went quiet"
    tap(board, "stop")
    return "Auto follows DIN Start and clock, and its own clock again 2 s after the clock stops"


def framed(data: bytes) -> list[bytes]:
    """The messages of a MIDI stream with real time bytes left out; fails if one is cut short."""
    out, at, data = [], 0, bytes(b for b in data if b < 0xF8)
    while at < len(data):
        status = data[at]
        assert status & 0x80, f"data byte without a status at {at}: {data.hex(' ')}"
        if status == 0xF0:
            end = data.index(0xF7, at)
            assert all(b < 0x80 for b in data[at + 1 : end]), f"SysEx broken up: {data[at : end + 1].hex(' ')}"
            size = end + 1 - at
        else:
            size = 2 if status & 0xE0 == 0xC0 else 3
            assert all(b < 0x80 for b in data[at + 1 : at + size]), f"message cut short: {data.hex(' ')}"
        out.append(data[at : at + size])
        at += size
    return out


def check_mk_thru() -> str:
    board = mk2000()
    host = board.usb.host
    host.enumerate()
    for track, keys in enumerate((("k0", "k2", "k4", "k5"), ("k7", "k9"))):
        hold(board, "seq")
        tap(board, f"k{track}")
        let_go(board, "seq")
        mk_record_steps(board, keys)
    global_setting(board, "Clock Receive", 1)  # Internal
    global_setting(board, "MIDI Thru", 1)
    global_setting(board, "USB to MIDI", 1)
    tap(board, "play", 40, 0)
    board.midi_out.clear()
    started = board.us / 1000
    sysex = bytes([0xF0, 0x7D, 1, 2, 3, 4, 5, 6, 7, 8, 0xF7])
    din_in = [0x99, 40, 100, 0xFE, 41, 100, 0xB9, 7, 90, 0xF8, *sysex[:5], 0xF8, *sysex[5:], 0x89, 40, 0, 41, 0]
    usb_out = b""
    for burst in range(8):
        board.midi_in += din_in
        host.midi_send(bytes([0x9A, 50 + burst, 90, 0x8A, 50 + burst, 0]))
        usb_out += host.midi_receive(60)
        board.run(40)
        usb_out += host.midi_receive(20)
    own = (board.us / 1000 - started) / (60000 / 120 / 24)
    tap(board, "stop")
    usb_out += host.midi_receive(40)
    din = framed(bytes(board.midi_out))
    usb = framed(usb_out)
    forwarded = [bytes([0x99, 40, 100]), bytes([0x99, 41, 100]), bytes([0xB9, 7, 90]), sysex]
    for messages, name in ((din, "DIN"), (usb, "USB")):
        for m in forwarded:
            assert messages.count(m) == 8, f"{name} out: {m.hex(' ')} {messages.count(m)} times"
    assert sum(m == bytes([0x9A, 50, 90]) for m in din) == 1 and not any(m[0] & 15 == 10 for m in usb)
    assert balanced(bytes(b"".join(m for m in din if len(m) == 3))), "every note off follows its note on"
    assert {0, 1} <= {m[0] & 15 for m in din if m[0] & 0xF0 == 0x90}, "the sequence played meanwhile"
    clocks = bytes(board.midi_out).count(0xF8)
    assert own - 2 <= clocks <= own + 3, f"{clocks} clocks in the time of {own:.0f}: incoming ones passed on"
    assert bytes(board.midi_out).count(0xFE) == 8 and 0xFE in usb_out
    board.midi_out.clear()
    assert request(board, 7, OP_VERSION) == b"\x670.1.0.0"
    assert bytes(board.midi_out) == b"", "the unit's own SysEx requests stay off DIN"
    global_setting(board, "MIDI Thru", -1)
    board.midi_out.clear()
    board.midi_in += [0x90, 60, 100, 0xF8]
    board.run(50)
    assert bytes(board.midi_out) == b"", "MIDI Thru off"
    return f"DIN in to DIN and USB, USB in to DIN, whole messages among the sequence's, its own {clocks} clocks only"


def note_ons(board: emu.Board) -> list[int]:
    data = bytes(b for b in board.midi_out if b < 0xF8)
    return [data[i + 1] for i in range(0, len(data) - 2, 3) if data[i] & 0xF0 == 0x90]


def record_live_at(board: emu.Board, key: str, note: int, after: float) -> float:
    """Play, Record on, `key` played `after` ms past the track's first note (F3) in the take, which
    begins at the next bar, Record off, Stop. Returns when the key's note went out, in ms past that
    F3; checks it sounded once in that pass."""
    tap(board, "play", 40, 0)
    tap(board, "record")
    board.run(1900)  # the take begins on the bar: 2 s after Play
    board.midi_out.clear()
    for _ in range(1000):
        board.run(1)
        if 53 in note_ons(board):
            break
    first = board.us / 1000
    board.midi_out.clear()
    board.run(first + after - board.us / 1000)
    board.press(key)
    for _ in range(50):
        board.run(1)
        if note in note_ons(board):
            break
    live = board.us / 1000 - first
    board.run(60)
    board.release(key)
    board.run(first + 480 - board.us / 1000)
    assert note_ons(board).count(note) == 1, f"heard once in the pass it was played: {note_ons(board)}"
    tap(board, "record")
    tap(board, "stop")
    board.midi_out.clear()
    return live


def after_first(board: emu.Board, note: int) -> list[float]:
    """Play two passes of a 500 ms track: ms from each pass's F3 to `note`."""
    events = [(t, n) for t, _c, n, v in play_from_top(board, 1040) if v]
    starts = [t for t, n in events if n == 53]
    return [t - max(s for s in starts if s <= t) for t, n in events if n == note and starts[0] <= t]


def check_mk_rec_quantize() -> str:
    board = mk2000()
    mk_record_steps(board, ("k0", "hold", "k4", "hold"))  # F3, rest, A3, rest: 500 ms
    shift_key(board, "record")  # Overdub: the live notes go into the rests
    global_setting(board, "Rec Quantize", -1)
    live = record_live_at(board, "k7", 60, 148)  # the key scan adds some 7 ms: 30 ms into step 2
    assert near(live, 155, 6), f"the key went out {live} ms after the first step"
    late = after_first(board, 60)
    assert len(late) == 2 and all(near(t, live, 6) for t in late), f"played back as played, {live}: {late}"
    shift_key(board, "k28")
    assert shows(board, "Track Quantized"), all_text(board)
    grid = after_first(board, 60)
    assert len(grid) == 2 and all(near(t, 125, 3) for t in grid), f"Quant puts it on the step: {grid}"
    shift_key(board, "k31")
    undone = after_first(board, 60)
    assert len(undone) == 2 and all(near(t, live, 6) for t in undone), f"Undo puts it back: {undone}"
    hold(board, "seq")
    tap(board, "encoder")
    let_go(board, "seq")
    menu_to(board, "Quantize")
    tap(board, "encoder")
    turn(board, -1)  # 50 %, as the stock Seq Settings offer
    tap(board, "encoder")
    tap(board, "back")
    half = after_first(board, 60)
    want = 125 + (live - 125) / 2
    assert len(half) == 2 and all(
        near(t, want, 6) for t in half
    )  # steps start on ticks of 5.2 ms, f"Quantize 50 %: half way, {want}: {half}"
    shift_key(board, "k31")
    save_pattern(board)
    board.run(2500)  # and the settings, a moment after
    again = mk2000(flash=bytes(board.flash.mem))
    kept = after_first(again, 60)
    assert len(kept) == 2 and all(near(t, live, 6) for t in kept), f"off the grid after a restart: {kept}"
    global_setting(again, "Rec Quantize", 1)
    record_live_at(again, "k9", 62, 405)  # 30 ms into step 4, quantized
    snapped = after_first(again, 62)
    assert len(snapped) == 2 and all(near(t, 375, 3) for t in snapped), f"Rec Quantize On: on the step: {snapped}"
    hold(again, "seq")
    turn(again, 1)
    let_go(again, "seq")
    turn(again, 2)  # step 3, A3
    tap(again, "encoder")
    turn(again, 6)  # Offset, after Tie
    tap(again, "encoder")
    turn(again, -5)
    tap(again, "encoder")
    assert shows(again, "Offset") and shows(again, "-25 %"), all_text(again)
    tap(again, "back")
    tap(again, "back")
    early = after_first(again, 57)
    assert len(early) == 2 and all(near(t, 250 - 31.25, 3) for t in early), f"Offset -25 %: {early}"
    return f"Rec Quantize Off keeps a note {live - 125:.0f} ms late, Quant, Undo, a restart, On snaps, step Offset"


def check_mk_count_in() -> str:
    board = mk2000()
    tap(board, "record")
    board.press("play")
    started, pressed = None, board.us
    for ms in range(2300):
        board.run(1)
        if ms == 40:
            board.release("play")
        if ms == 1200:
            assert shows(board, "Count-in: 2"), all_text(board)
            tap(board, "k0", 30, 0)  # a key during the count-in sounds and is not recorded
        if started is None and 0xFA in board.midi_out:
            started = (board.us - pressed) / 1000
    assert started is not None and near(started, 2000, 12), f"the pattern starts after a bar of 2 s: {started}"
    board.run(started + 2250 - (board.us - pressed) / 1000 - 30)  # to the third step of the second pass
    tap(board, "k7", 60)
    tap(board, "record")  # a free take from the first tick: ends at the next bar, two bars long
    board.run(2000)
    board.midi_out.clear()
    times = [(t, n) for t, n in timed_notes(board, 8000)]
    assert {n for _t, n in times} == {60} and len(times) == 2, f"only the note played after the count-in: {times}"
    assert near(times[1][0] - times[0][0], 4000, 3), times
    tap(board, "stop")
    tap(board, "record")
    tap(board, "play")
    board.run(500)
    tap(board, "stop")
    board.run(100)
    board.midi_out.clear()
    board.run(2500)
    assert 0xFA not in board.midi_out, "Stop during the count-in calls it off"
    return "Record then Play counts a bar, starts on the bar, records after it; Stop calls it off"


CHECKS = {
    "stock usb": check_stock_usb,
    "stock keys cv": check_stock_keys_cv,
    "stock clock": check_stock_clock,
    "stock sync in": check_stock_sync_in,
    "stock din in": check_stock_din_in,
    "stock 37 keys": check_stock_37,
    "sdk usb": check_sdk_usb,
    "sdk cv": check_sdk_cv,
    "sdk flash": check_sdk_flash,
    "mk2000 identity": check_mk_identity,
    "mk2000 channels": check_mk_channels,
    "mk2000 sequence": check_mk_sequence,
    "mk2000 patterns": check_mk_patterns,
    "mk2000 arp": check_mk_arp,
    "mk2000 arp to seq": check_mk_arp_to_seq,
    "mk2000 step page": check_mk_step_page,
    "mk2000 track settings": check_mk_track_settings,
    "mk2000 global settings": check_mk_global_settings,
    "mk2000 chain": check_mk_chain,
    "mk2000 play again": check_mk_play_again,
    "mk2000 looper": check_mk_looper,
    "mk2000 lengths": check_mk_lengths,
    "mk2000 step page mute": check_mk_step_page_mute,
    "mk2000 arp rate gate": check_mk_arp_rate_gate,
    "mk2000 arp record": check_mk_arp_record,
    "mk2000 arp to seq playing": check_mk_arp_to_seq_playing,
    "mk2000 handover": check_mk_handover,
    "mk2000 undo group": check_mk_undo_group,
    "mk2000 acceptance": check_mk_acceptance,
    "mk2000 program": check_mk_program,
    "mk2000 edit keys": check_mk_edit_keys,
    "mk2000 solo tempo transpose": check_mk_solo_tempo_transpose,
    "mk2000 step fields": check_mk_step_fields,
    "mk2000 track menu": check_mk_track_menu,
    "mk2000 global menu": check_mk_global_menu,
    "mk2000 controls": check_mk_controls,
    "mk2000 mutate": check_mk_mutate,
    "mk2000 cv": check_mk_cv,
    "mk2000 calibration": check_mk_calibration,
    "mk2000 shared notes": check_mk_shared_notes,
    "mk2000 step list": check_mk_step_list,
    "mk2000 spice": check_mk_spice,
    "mk2000 scale": check_mk_scale,
    "mk2000 user scale": check_mk_user_scale,
    "mk2000 chord": check_mk_chord,
    "mk2000 arp settings": check_mk_arp_settings,
    "mk2000 count-in": check_mk_count_in,
    "mk2000 rec quantize": check_mk_rec_quantize,
    "mk2000 sync midi": check_mk_sync_midi,
    "mk2000 sync transport": check_mk_sync_transport,
    "mk2000 sync jack": check_mk_sync_jack,
    "mk2000 sync auto": check_mk_sync_auto,
    "mk2000 thru": check_mk_thru,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("words", nargs="*", help="run only the checks whose name contains one of these")
    parser.add_argument(
        "--patterns", type=Path, help="a .keystep2 export: check that the stock firmware reads it from flash"
    )
    args = parser.parse_args()
    checks = dict(CHECKS)
    if args.patterns:
        checks["stock patterns"] = lambda: check_patterns(args.patterns)
    failures = 0
    for name, check in checks.items():
        if args.words and not any(word in name for word in args.words):
            continue
        try:
            print(f"ok    {name}: {check()}", flush=True)
        except (AssertionError, FileNotFoundError) as e:
            failures += 1
            print(f"FAIL  {name}: {e}", flush=True)
    print(f"{failures} failed" if failures else "all passed")
    return failures


if __name__ == "__main__":
    sys.exit(main())
