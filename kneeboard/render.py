from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from jtac.coords import latlon_to_utm

# Portrait kneeboard page
WIDTH = 1024
HEIGHT = 1536

# Fixed name so each new brief overwrites the same page (pilot "rewrote" it).
LIVE_FILENAME = "01_DCS-ATC_CAS_9LINE.png"

KNEEBOARD_FOLDERS = {
    "FA-18C_hornet": ["FA-18C_hornet"],
    "F-16C_50": ["F-16C_50"],
    "A-10C_2": ["A-10C_2", "A-10C"],
    "AH-64D_BLK_II": ["AH-64D_BLK_II"],
    "F-15ESE": ["F-15ESE"],
}


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    windir = os.environ.get("WINDIR", r"C:\Windows")
    fonts_dir = Path(windir) / "Fonts"
    names = (
        ["comic.ttf", "segoepr.ttf", "consolab.ttf", "arialbd.ttf"]
        if bold
        else ["comic.ttf", "segoepr.ttf", "consola.ttf", "comic.ttf", "arial.ttf", "segoeui.ttf"]
    )
    for name in names:
        path = fonts_dir / name
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    words = str(text).split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        trial = f"{cur} {w}"
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def render_nine_line_page(
    nine: dict[str, Any] | None,
    *,
    aircraft_name: str = "",
    package_name: str = "",
    tasking: str = "",
    terminal: str = "",
    callsign: str = "",
    tgt_lat: float | None = None,
    tgt_lon: float | None = None,
    brief_number: int = 1,
    awaiting: bool = False,
) -> Image.Image:
    """
    Pilot notepad style: looks like a handwritten CAS card.
    When a new 9-line arrives, rewrite the same file so the kneeboard page updates.
    """
    # Paper tones
    paper = (232, 222, 198)
    rule = (198, 186, 158)
    ink = (28, 32, 40)
    muted = (90, 80, 60)
    accent = (40, 70, 120)
    warn = (140, 50, 40)

    img = Image.new("RGB", (WIDTH, HEIGHT), paper)
    draw = ImageDraw.Draw(img)
    title = _font(40, bold=True)
    label_f = _font(26, bold=True)
    ink_f = _font(28)
    small = _font(22)

    # Ruled notepad lines
    for yy in range(110, HEIGHT - 80, 36):
        draw.line((48, yy, WIDTH - 48, yy), fill=rule, width=1)

    y = 36
    draw.text((48, y), "CAS 9-LINE  (PILOT COPY)", font=title, fill=ink)
    y += 48
    stamp = datetime.now(timezone.utc).strftime("%H%MZ")
    meta = f"Brief #{brief_number}   copied {stamp}"
    if callsign:
        meta = f"{callsign}   " + meta
    draw.text((48, y), meta, font=small, fill=muted)
    if aircraft_name or package_name:
        draw.text(
            (48, y + 26),
            " / ".join(x for x in [aircraft_name, package_name] if x),
            font=small,
            fill=muted,
        )
        y += 26
    y += 40

    agencies = []
    if tasking:
        agencies.append(f"Tasking: {tasking}")
    if terminal:
        agencies.append(f"Terminal: {terminal}")
    if agencies:
        draw.text((48, y), "   ".join(agencies), font=small, fill=accent)
        y += 36

    if awaiting or not nine:
        draw.text((48, y + 20), "WAITING FOR 9-LINE…", font=title, fill=muted)
        draw.text((48, y + 80), "When JTAC passes a brief, this page fills in automatically.", font=ink_f, fill=ink)
        draw.text((48, y + 120), "In DCS: flip kneeboard away and back to refresh.", font=small, fill=muted)
        _footer(draw, small, muted)
        return img

    rows = [
        ("1", "IP / BP", nine.get("line1") or nine.get("ip")),
        ("2", "Heading", nine.get("line2") or nine.get("heading")),
        ("3", "Distance", nine.get("line3") or nine.get("distance")),
        ("4", "Elev", nine.get("line4") if nine.get("line4") is not None else nine.get("elevation")),
        ("5", "Description", nine.get("line5") or nine.get("description")),
        ("6", "Location", nine.get("line6") or nine.get("location")),
        ("7", "Mark", nine.get("line7") or nine.get("mark")),
        ("8", "Friendlies", nine.get("line8") or nine.get("friendlies")),
        ("9", "Egress", nine.get("line9") or nine.get("egress")),
    ]

    for num, label, value in rows:
        # Left gutter number like a filled form
        draw.text((52, y), f"{num}.", font=label_f, fill=accent)
        draw.text((100, y), label.upper(), font=small, fill=muted)
        y += 28
        for wrapped in _wrap(draw, str(value if value is not None else "—"), ink_f, WIDTH - 140):
            draw.text((100, y), wrapped, font=ink_f, fill=ink)
            y += 32
        y += 6

    y += 8
    draw.text((52, y), "REMARKS", font=label_f, fill=accent)
    y += 30
    remarks = nine.get("remarks") or ["none"]
    if isinstance(remarks, str):
        remarks = [remarks]
    for r in remarks:
        for wrapped in _wrap(draw, f"- {r}", ink_f, WIDTH - 140):
            draw.text((100, y), wrapped, font=ink_f, fill=ink)
            y += 30

    y += 10
    draw.text((52, y), "RESTRICTIONS", font=label_f, fill=warn)
    y += 30
    restr = nine.get("restrictions") or ["none"]
    if isinstance(restr, str):
        restr = [restr]
    for r in restr:
        for wrapped in _wrap(draw, f"- {r}", ink_f, WIDTH - 140):
            draw.text((100, y), wrapped, font=ink_f, fill=ink)
            y += 30

    if tgt_lat is None and nine.get("tgt_lat") is not None:
        tgt_lat = float(nine["tgt_lat"])
    if tgt_lon is None and nine.get("tgt_lon") is not None:
        tgt_lon = float(nine["tgt_lon"])
    if tgt_lat is not None and tgt_lon is not None:
        y += 12
        utm = latlon_to_utm(tgt_lat, tgt_lon)
        draw.text((52, y), "TGT UTM (backup)", font=label_f, fill=accent)
        y += 30
        draw.text((100, y), utm.cdu_hint(), font=ink_f, fill=ink)
        y += 30
        draw.text((100, y), f"{tgt_lat:.5f} / {tgt_lon:.5f}", font=ink_f, fill=ink)

    _footer(draw, small, muted)
    return img


def _footer(draw: ImageDraw.ImageDraw, font: ImageFont.ImageFont, color: tuple[int, int, int]) -> None:
    y = HEIGHT - 64
    draw.line((48, y, WIDTH - 48, y), fill=(198, 186, 158), width=2)
    draw.text(
        (48, y + 12),
        "Live page — new 9-line overwrites this card. Cycle kneeboard in DCS to refresh.",
        font=font,
        fill=color,
    )


def default_kneeboard_root(profile: str = "DCS") -> Path:
    from bridge.install import safe_profile_name

    home = Path(os.environ.get("USERPROFILE") or Path.home())
    sg = (home / "Saved Games").resolve()
    root = (sg / safe_profile_name(profile) / "Kneeboard").resolve()
    if not root.is_relative_to(sg):
        raise ValueError(f"kneeboard path escapes Saved Games: {profile!r}")
    return root


def _safe_kneeboard_filename(filename: str) -> str:
    base = Path(str(filename)).name
    if not base.lower().endswith(".png") or base in {".", ".."} or ".." in base:
        raise ValueError(f"invalid kneeboard filename: {filename!r}")
    return base


def write_kneeboard_image(
    img: Image.Image,
    *,
    aircraft_id: str,
    filename: str,
    profile: str = "DCS",
    also_local: Path | None = None,
) -> list[Path]:
    """Write a ready PNG into global + aircraft Kneeboard folders."""
    root = default_kneeboard_root(profile)
    safe_name = _safe_kneeboard_filename(filename)
    targets = [root]
    for folder in KNEEBOARD_FOLDERS.get(aircraft_id, [aircraft_id] if aircraft_id else []):
        # Aircraft subfolder is a single path segment only
        seg = Path(str(folder)).name
        if seg and seg not in {".", ".."}:
            targets.append(root / seg)
    if also_local is not None:
        targets.append(Path(also_local).resolve())

    written: list[Path] = []
    for folder in targets:
        folder.mkdir(parents=True, exist_ok=True)
        folder_res = folder.resolve()
        path = (folder_res / safe_name).resolve()
        if not path.is_relative_to(folder_res):
            raise ValueError(f"kneeboard path escapes folder: {filename!r}")
        tmp = path.with_suffix(path.suffix + ".tmp")
        img.save(tmp, format="PNG", optimize=True)
        os.replace(tmp, path)
        written.append(path)
    return written


def write_kneeboard_pages(
    nine: dict[str, Any] | None,
    *,
    aircraft_id: str,
    aircraft_name: str = "",
    package_name: str = "",
    tasking: str = "",
    terminal: str = "",
    callsign: str = "",
    tgt_lat: float | None = None,
    tgt_lon: float | None = None,
    profile: str = "DCS",
    also_local: Path | None = None,
    brief_number: int = 1,
    awaiting: bool = False,
    filename: str = LIVE_FILENAME,
) -> list[Path]:
    """Overwrite the live kneeboard PNG in global + aircraft Kneeboard folders."""
    img = render_nine_line_page(
        nine,
        aircraft_name=aircraft_name,
        package_name=package_name,
        tasking=tasking,
        terminal=terminal,
        callsign=callsign,
        tgt_lat=tgt_lat,
        tgt_lon=tgt_lon,
        brief_number=brief_number,
        awaiting=awaiting,
    )
    return write_kneeboard_image(
        img,
        aircraft_id=aircraft_id,
        filename=filename,
        profile=profile,
        also_local=also_local,
    )
