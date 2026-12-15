"""Portable review queues and contact sheets for an oriented image."""

import csv
from contextlib import contextmanager
from io import StringIO
from itertools import islice
from math import ceil, floor
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont

from .core import _spreadsheet_text


@contextmanager
def _atomic_output(path):
    path = Path(path)
    with NamedTemporaryFile(dir=path.parent, prefix=".review-", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        yield temporary
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_review_queue(path, grains, measurements, unit):
    """Export current annotations and their current review/measurement state."""
    by_id = {item.grain_id: item for item in measurements}
    with _atomic_output(path) as draft, draft.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("grain_id", "status", "flagged", "review_note", "area", "equivalent_diameter", "length_unit"))
        for grain in grains:
            item = by_id.get(grain.id)
            writer.writerow((
                _spreadsheet_text(grain.id), item.status if item else ("confirmed" if grain.confirmed else "pending"),
                grain.review_flagged, _spreadsheet_text(grain.review_note),
                item.area if item else None, item.equivalent_diameter if item else None, unit,
            ))


def _thumbnail(image, polygon, size):
    xx, yy = zip(*polygon.exterior_points)
    margin = max(4, ceil(max(max(xx) - min(xx), max(yy) - min(yy)) * 0.12))
    left = max(0, floor(min(xx)) - margin)
    top = max(0, floor(min(yy)) - margin)
    right = min(image.width, ceil(max(xx)) + margin)
    bottom = min(image.height, ceil(max(yy)) + margin)
    if right <= left or bottom <= top:
        return None
    width, height = right - left, bottom - top
    scale = min(size[0] / width, size[1] / height)
    dimensions = max(1, round(width * scale)), max(1, round(height * scale))
    crop = image.resize(dimensions, Image.Resampling.LANCZOS, (left, top, right, bottom)).convert("RGB")
    draw = ImageDraw.Draw(crop)
    sx, sy = crop.width / width, crop.height / height
    for part in polygon.parts:
        for ring, color in [(part.points, "#ffd267"), *((hole, "#68eadb") for hole in part.holes)]:
            vertices = [((x - left) * sx, (y - top) * sy) for x, y in ring]
            draw.line([*vertices, vertices[0]], fill=color, width=2)
    return crop


def _contact_font():
    for name in ("msyh.ttc", "NotoSansCJK-Regular.ttc"):
        try:
            return ImageFont.truetype(name, 13)
        except OSError:
            pass
    return ImageFont.load_default(size=13)


def _caption(draw, grain_id, state, font, width):
    text = " ".join(grain_id.split())
    if draw.textlength(f"{text}  [{state}]", font=font) <= width:
        return f"{text}  [{state}]"
    text = text[:width]
    while text and draw.textlength(f"{text}…  [{state}]", font=font) > width:
        text = text[:-1]
    return f"{text}…  [{state}]"


def write_contact_sheet(path, image, grains):
    """Write one ZIP of PNG contact-sheet pages and return its page count."""
    cols, rows, tile_w, tile_h = 4, 5, 228, 190
    source = iter(grains)
    group = list(islice(source, cols * rows))
    if not group:
        raise ValueError("没有可导出复核缩略图的颗粒。")

    font = _contact_font()
    index = StringIO(newline="")
    writer = csv.writer(index)
    writer.writerow(("page", "tile", "grain_id", "confirmed", "flagged", "crop_available"))
    page = 0
    with _atomic_output(path) as draft, ZipFile(draft, "w") as bundle:
        while group:
            page += 1
            name = f"page-{page:04d}.png"
            with Image.new("RGB", (cols * tile_w, ceil(len(group) / cols) * tile_h), "#14211b") as sheet:
                draw = ImageDraw.Draw(sheet)
                for tile, grain in enumerate(group):
                    left, top = tile % cols * tile_w, tile // cols * tile_h
                    crop = _thumbnail(image, grain.polygon, (tile_w - 14, tile_h - 33))
                    if crop is None:
                        draw.text((left + 8, top + 18), "Outside image", fill="#c4d1c9", font=font)
                    else:
                        with crop:
                            sheet.paste(crop, (left + (tile_w - crop.width) // 2, top + 7))
                    state = "flagged" if grain.review_flagged else ("confirmed" if grain.confirmed else "pending")
                    caption = _caption(draw, grain.id, state, font, tile_w - 16)
                    draw.text((left + 8, top + tile_h - 22), caption, fill="#eef7f1", font=font)
                    writer.writerow((name, tile + 1, _spreadsheet_text(grain.id), grain.confirmed,
                                     grain.review_flagged, crop is not None))
                with bundle.open(name, "w") as png:
                    sheet.save(png, format="PNG")
            group = list(islice(source, cols * rows))
        bundle.writestr("index.csv", index.getvalue().encode("utf-8-sig"))
    return page
