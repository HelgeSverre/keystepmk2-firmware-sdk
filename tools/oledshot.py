"""Save the MK2000 display at its native 128 x 32 as PNG files, in scenes played on the emulator.

    uv run --with unicorn tools/oledshot.py [out-dir] [scene ...]
    uv run tools/oledshot.py --compare sdk-dir stock-dir out-dir

Each scene is written as <name>.png (1:1, white on black) and <name>@4x.png (scaled, for reading).
The scenes drive the firmware with the same helpers as tools/emutest.py; nothing here is checked.
EMU_BUILD picks the build: EMU_BUILD=sdk/build/stock-fonts after `make -C sdk APP=mk2000 FONTS=stock`
shows the same scenes in the stock firmware's fonts. --compare stacks two runs' scenes, the first
over the second, at 4x into <out-dir>/<name>.png (keep stock-font output out of the repository).
"""

import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import emutest as t


def png(path: Path, rows: list[list[int]], scale: int = 1) -> None:
    """A greyscale PNG of 0/1 pixels, written with zlib alone."""
    h, w = len(rows) * scale, len(rows[0]) * scale
    raw = b"".join(
        b"\x00" + bytes(255 if px else 0 for px in row for _ in range(scale)) for row in rows for _ in range(scale)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    head = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )


def save(board, out: Path, name: str) -> None:
    rows = [[board.oled.pixel(x, y) for x in range(128)] for y in range(32)]
    png(out / f"{name}.png", rows)
    png(out / f"{name}@4x.png", rows, 4)
    print(f"saved {out / name}.png")


def select(board, key: str) -> None:
    t.hold(board, "seq")
    t.tap(board, key)
    t.let_go(board, "seq")


def four_tracks(board) -> None:
    """Track 1 four steps, track 2 a one-bar take, track 3 three steps muted, track 4 empty."""
    t.mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    select(board, "k2")
    t.mk_record_steps(board, ("k7", "hold", "k9"))
    t.hold(board, "seq")
    t.tap(board, "k6")  # numbered 3: mute track 3
    t.let_go(board, "seq")
    select(board, "k1")
    t.tap(board, "play", 40, 0)
    t.tap(board, "record")
    board.run(2000)
    for key in ("k12", "k14", "k16", "k12"):
        t.tap(board, key, 60, 400)
    t.tap(board, "record")
    board.run(1500)


def scene_overview(board, out: Path) -> None:
    four_tracks(board)
    board.run(700)
    save(board, out, "overview")


def scene_armed(board, out: Path) -> None:
    four_tracks(board)
    select(board, "k3")
    t.tap(board, "record")
    board.run(300)
    save(board, out, "armed")


def scene_queued(board, out: Path) -> None:
    four_tracks(board)
    t.shift_key(board, "k27")  # Double: the length waits for the pass
    board.run(200)
    save(board, out, "double-queued")
    board.run(1500)
    save(board, out, "overview-queued")


def scene_length(board, out: Path) -> None:
    four_tracks(board)
    t.hold(board, "shift", "tempo")
    t.tap(board, "k5")  # 2 bars
    save(board, out, "length-layer")
    t.let_go(board, "tempo", "shift")


def scene_overlay(board, out: Path) -> None:
    four_tracks(board)
    t.shift_key(board, "k21")  # Time Div faster: queued for the track's next loop
    board.run(100)
    save(board, out, "overlay")


def scene_menu(board, out: Path) -> None:
    t.mk_record_steps(board, ("k0", "k2", "k4"))
    t.tap(board, "encoder")
    board.run(100)
    save(board, out, "menu")


def scene_step(board, out: Path) -> None:
    t.mk_record_steps(board, ("k0", "k2"))
    t.hold(board, "seq")
    t.turn(board, 1)
    t.let_go(board, "seq")
    board.run(100)
    save(board, out, "step-page")
    t.tap(board, "encoder")
    board.run(100)
    save(board, out, "step-fields")


def scene_arp(board, out: Path) -> None:
    t.tap(board, "arp")
    t.hold(board, "arp")
    t.tap(board, "k21")  # Arp + a Time Div key: the rate
    board.run(100)
    save(board, out, "arp-rate")
    t.let_go(board, "arp")


def scene_stopped(board, out: Path) -> None:
    t.mk_record_steps(board, ("k0", "k2", "k4", "k5"))
    save(board, out, "stopped")


SCENES = {
    "overview": scene_overview,
    "armed": scene_armed,
    "queued": scene_queued,
    "length": scene_length,
    "stopped": scene_stopped,
    "overlay": scene_overlay,
    "menu": scene_menu,
    "step": scene_step,
    "arp": scene_arp,
}


def read_png(path: Path) -> list[list[int]]:
    """The 0/1 pixels of a PNG this file wrote."""
    data, at, idat = path.read_bytes(), 8, b""
    while at < len(data):
        n, kind = struct.unpack(">I4s", data[at : at + 8])
        if kind == b"IHDR":
            w, h = struct.unpack(">II", data[at + 8 : at + 16])
        if kind == b"IDAT":
            idat += data[at + 8 : at + 8 + n]
        at += 12 + n
    raw = zlib.decompress(idat)
    return [[1 if raw[y * (w + 1) + 1 + x] else 0 for x in range(w)] for y in range(h)]


def compare(first: Path, second: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for a in sorted(first.glob("*.png")):
        b = second / a.name
        if "@" in a.name or not b.exists():
            continue
        top, bottom = read_png(a), read_png(b)
        gap = [[0] * 128 for _ in range(2)] + [[1] * 128] + [[0] * 128 for _ in range(2)]
        png(out / a.name, top + gap + bottom, 4)
        print(f"saved {out / a.name}")


def main() -> int:
    if sys.argv[1:2] == ["--compare"]:
        compare(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
        return 0
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/previews")
    names = sys.argv[2:] or list(SCENES)
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        SCENES[name](t.mk2000(), out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
