"""Transparent line work. SVG coordinates remain on the oriented photo's pixel grid."""

FILES = {"contours.png", "contours-numbered.png", "contours.svg", "contours-numbered.svg"}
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

    w, h = size
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", version="1.1",
                      width=str(w), height=str(h), viewBox=f"0 0 {w} {h}")
    paths = ET.SubElement(root, "g", id="contours", stroke=INK, fill="none",
                          **{"stroke-width": str(_pen(size)), "stroke-linejoin": "round", "fill-rule": "evenodd"})
    numbers = ET.SubElement(root, "g", id="grain-labels", fill=INK,
                            **{"font-size": str(5 * _pen(size) + 8), "font-family": "Arial, sans-serif"}) if labels else None
    for index, grain in enumerate(grains, 1):
        polygon = grain.polygon
        data = " ".join("M" + " L".join(f"{_number(x)} {_number(y)}" for x, y in ring) + " Z"
                        for ring in polygon.rings)
        ET.SubElement(paths, "path", id=f"grain-{index}", d=data, **{
            "data-grain-id": _text(grain.id), "data-category": _text(grain.category),
            "data-part-rings": ",".join(str(len(part.rings)) for part in polygon.parts),
        })
        if labels:
            x, y = _label(grain, size)
            ET.SubElement(numbers, "text", id=f"label-{index}", x=str(x), y=str(y+5*_pen(size)+8)).text = _text(grain.id)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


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
