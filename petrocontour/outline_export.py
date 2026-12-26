"""Transparent line work. SVG coordinates remain on the oriented photo's pixel grid."""

FILES = {"contours.png", "contours-numbered.png", "contours.svg", "contours-numbered.svg"}
EDITABLE = "CorelDRAW-可编辑轮廓.svg"
NUMBERED = "CorelDRAW-可编辑轮廓-带编号.svg"
INK = "#174da1"


def _pen(size):
    return max(1, round(max(size) / 1550))


def _label(grain, size):
    # A multipart centroid can fall in the intervening vein. Anchor on the first outline.
    x, y = grain.polygon.points[0]
    font = 5 * _pen(size) + 8
    return (max(0, min(x + 2, size[0] - font * .65 * len(grain.id))),
            max(0, min(y + 2, size[1] - font * 1.2)))


def _text(value):
    return "".join(c for c in value if ord(c) >= 32 and c not in "\ufffe\uffff")


def _number(v):
    return str(int(v)) if v.is_integer() else repr(v)


def contour_svg(grains, size, *, labels=False):
    """One independently editable compound path per grain, no bitmap or clipping wrapper."""
    from xml.etree import ElementTree as ET
    from .progress import report

    w, h = size
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", version="1.1",
                      width=str(w), height=str(h), viewBox=f"0 0 {w} {h}")
    # Do not rely on group-level style inheritance. A drawing program can now
    # move a single path out of the document without losing its stroke.
    stroke = str(_pen(size))
    numbers = []
    for index, grain in enumerate(grains, 1):
        if index % 512 == 0:
            report("生成可编辑 SVG", index, len(grains) if hasattr(grains, "__len__") else 0)
        polygon = grain.polygon
        data = " ".join("M" + " L".join(f"{_number(x)} {_number(y)}" for x, y in ring) + " Z"
                        for ring in polygon.rings)
        ET.SubElement(root, "path", id=f"grain-{index}", d=data, stroke=INK, fill="none", **{
            "stroke-width": stroke, "stroke-linejoin": "round", "fill-rule": "evenodd",
            "data-grain-id": _text(grain.id), "data-category": _text(grain.category),
            "data-part-rings": ",".join(str(len(part.rings)) for part in polygon.parts),
        })
        if labels:
            x, y = _label(grain, size)
            text = ET.Element("text", id=f"label-{index}", fill=INK, x=str(x), y=str(y+5*_pen(size)+8),
                              **{"font-size": str(5 * _pen(size) + 8), "font-family": "Arial"})
            text.text = _text(grain.id)
            numbers.append(text)
    root.extend(numbers)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def save_vector(path, grains, size, labels=False):
    """Atomically publish an independent SVG, without a raster or a CSD dependency."""
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    if path.suffix.lower() != ".svg" or path.is_symlink():
        raise ValueError("请指定独立的 .svg 文件。")
    data = contour_svg(grains, size, labels=labels)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def write_contours(folder, grains, size):
    """Write both variants without retaining multiple full-resolution raster buffers."""
    from PIL import Image, ImageDraw, ImageFont

    grains = tuple(grains)
    for suffix in ("", "-numbered"):
        (folder / f"contours{suffix}.svg").write_bytes(contour_svg(grains, size, labels=bool(suffix)))
    with Image.new("RGBA", size, (0, 0, 0, 0)) as layer:
        drawing = ImageDraw.Draw(layer)
        stroke = _pen(size)
        for grain in grains:
            for ring in grain.polygon.rings:
                drawing.line((*ring, ring[0]), fill=INK, width=stroke, joint="curve")
        layer.save(folder / "contours.png")
        try:
            font = ImageFont.truetype("segoeui.ttf", 5 * stroke + 8)
        except OSError:
            font = ImageFont.load_default(size=5 * stroke + 8)
        for grain in grains:
            drawing.text(_label(grain, size), grain.id, fill=INK, font=font,
                         stroke_width=1, stroke_fill="#ffffff")
        layer.save(folder / "contours-numbered.png")
