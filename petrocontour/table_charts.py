"""Editable, resolution-independent plots of the observed two-dimensional sizes."""

from math import ceil, floor, log10
from xml.etree import ElementTree as ET

INK = "#1c3148"
GRAY = "#53677b"
BLUE = "#255eb5"
RUST = "#b54a1a"
COLORS = ("#007974", "#bf5721", "#6653ac", "#2c71be", "#ab3d69", "#6a7826",
          "#8d6333", "#0087a4", "#4b568e", "#b23630", "#3b6d42", "#89488d")
MAX_COMPARE = len(COLORS)
NAMES = {"histogram": "粒度频率分布", "cumulative": "累计粒度分布", "comparison": "各表累计分布对比",
         "curves": "原表CSD曲线", "by_field": "各视野CSD对比"}


def _element(root, name, **attrs):
    return ET.SubElement(root, name, {key.replace("_", "-"): f"{v:.3f}" if isinstance(v, float) else str(v)
                                       for key, v in attrs.items()})


def _text(svg, x, y, label, *, size=16, color=GRAY, align="start", bold=False):
    text = _element(svg, "text", x=x, y=y, fill=color, text_anchor=align, font_size=size,
                    font_weight="bold" if bold else "normal", font_family="Microsoft YaHei UI")
    text.text = str(label)


def _line(svg, x1, y1, x2, y2, color, width=1, **attrs):
    _element(svg, "line", x1=x1, x2=x2, y1=y1, y2=y2, stroke=color, stroke_width=width, **attrs)


def _tick_step(span):
    raw = span/6
    factor = 10**floor(log10(raw))
    return next(n for n in (1, 2, 2.5, 5, 10) if n >= raw/factor) * factor


def _abbrev(label):
    short = label.rsplit(" / ", 1)[-1]
    return short if len(short) <= 13 else short[:6] + "…" + short[-6:]


def _steps(dist, x, y):
    # Preserve the first and last step in each 1/4 SVG unit. CSV retains all original steps.
    points = []
    for value, count in dist.steps:
        pixel = round(x(value)*4)
        point = (pixel, x(value), y(100*count/dist.count))
        if len(points) > 1 and points[-1][0] == points[-2][0] == pixel:
            points[-1] = point
        else:
            points.append(point)
    return " ".join(f"H{a:.3f} V{b:.3f}" for _, a, b in points)


def chart_svg(result, kind):
    """Histogram percentages and empirical CDF use grain counts, never section areas."""
    overall = result.total
    histogram, compare = kind == "histogram", kind == "comparison"
    parts = result.distributions[1:] if compare else []
    legend_rows = ceil(len(parts)/3)
    width, height = 960, 490 + 30*legend_rows
    left, right, top, bottom = 81, width-38, 96+30*legend_rows, height-72
    x_min, x_max = result.histogram[0][0], result.histogram[-1][1]
    tick = _tick_step(x_max-x_min)
    x_min, x_max = floor(x_min/tick)*tick, ceil(x_max/tick)*tick
    y_step = _tick_step(max(c for _, _, c in result.histogram)*100/overall.count) if histogram else 20
    y_max = y_step * ceil(max(c for _, _, c in result.histogram)*100/overall.count/y_step) if histogram else 100

    def x(v):
        return left+(right-left)*(v-x_min)/(x_max-x_min)

    def y(pct):
        return bottom-(bottom-top)*pct/y_max

    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", version="1.1",
                     viewBox=f"0 0 {width} {height}", width=str(width), height=str(height))
    ET.SubElement(svg, "title").text = NAMES[kind]
    _element(svg, "rect", width=width, height=height, fill="#ffffff")
    _text(svg, 32, 40, NAMES[kind], size=23, color=INK, bold=True)
    prefix = "合并 " if compare else ""
    _text(svg, right, 39, f"{prefix}n = {overall.count:,}   /   D50 = {overall.p50:.5g} {result.length_label}",
          align="end", size=18, color=INK)
    _text(svg, 32, top-21, "频率 (%)" if histogram else "累计颗数占比 (%)", size=16)
    for n, record in enumerate(parts):
        a, b = 36+302*(n % 3), 68 + (n//3)*30
        _line(svg, a, b-5, a+25, b-5, COLORS[n], 3)
        _text(svg, a+34, b, f"{n+1:02}  {_abbrev(record.name)}   n={record.count:,}", size=14)
    for i in range(round(y_max/y_step)+1):
        value = i*y_step
        _line(svg, left, y(value), right, y(value), "#dbe3ed")
        _text(svg, left-13, y(value)+5, f"{value:.4g}", align="end")
    ticks = [x_min+i*tick for i in range(round((x_max-x_min)/tick)+1)]
    digits = 4
    while len({f"{v:.{digits}g}" for v in ticks}) < len(ticks) and digits < 16:
        digits += 1
    for value in ticks:
        _line(svg, x(value), bottom, x(value), bottom+6, GRAY)
        _text(svg, x(value), bottom+27, f"{value:.{digits}g}", align="middle")
    if histogram:
        for i, (low, high, n) in enumerate(result.histogram, 1):
            level = y(100*n/overall.count)
            _element(svg, "rect", id=f"bin-{i}", x=x(low)+.8, y=level, width=max(.1, x(high)-x(low)-1.6),
                     height=bottom-level, fill=BLUE, fill_opacity=.86)
            if n and x(high)-x(low) > 10*len(str(n))+8:
                inside = bottom-level > 28
                _text(svg, (x(high)+x(low))/2, level+21 if inside else level-7,
                      n, size=15, color="#ffffff" if inside else INK, align="middle")
        _text(svg, right, top-21, "柱形标注为颗数", size=14, align="end")
    else:
        for i, dist in enumerate(parts or [overall]):
            d = f"M{left} {bottom} {_steps(dist, x, y)} H{right}"
            _element(svg, "path", d=d, id=f"series-{i+1}", fill="none", stroke=COLORS[i] if compare else BLUE,
                     stroke_width=2.4 if compare else 3.0, stroke_linejoin="round")
    if not compare:
        px = x(overall.p50)
        _line(svg, px, top, px, bottom, RUST, 2, stroke_dasharray="6 5")
        _text(svg, px+6 if px < right-55 else px-6, top-5, "D50", size=14, color=RUST,
              align="start" if px < right-55 else "end")
    _line(svg, left, top, left, bottom, GRAY)
    _line(svg, left, bottom, right, bottom, GRAY)
    _text(svg, (left+right)/2, height-14, f"二维{result.metric} ({result.length_label})",
          align="middle", size=18, color=INK)
    return ET.tostring(svg, encoding="utf-8", xml_declaration=True)


def make_charts(result):
    from .table_curves import CurveData
    from .table_input import unit_text

    if isinstance(result, CurveData):
        return {"curves": curve_svg(result.curves, unit_text(result.unit), imported=True)}
    kinds = ["histogram", "cumulative"]
    if 1 < len(result.sources) <= MAX_COMPARE:
        kinds.append("comparison")
    charts = {key: chart_svg(result, key) for key in kinds}
    if result.field_curves:
        charts["by_field"] = curve_svg(result.field_curves, "mm", imported=False)
    return charts


def curve_svg(curves, unit, *, imported):
    """Draw distinct series and isolated points. Preserve gaps at every missing log density."""
    points = [pt for _, rows in curves for pt in rows]
    xs = [p[0] for p in points]
    ys = [p[1] for p in points if p[1] is not None]
    title = "原表 CSD 曲线" if imported else "各视野 CSD 对比"
    width, height = 960, 490+30*ceil(len(curves)/3)
    left, right, top, bottom = 85, width-44, height-394, height-72
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    if xmin == xmax:
        xmin, xmax = xmin*.95, xmax*1.05
    if ymin == ymax:
        delta = max(1., abs(ymin)*.05)
        ymin, ymax = ymin-delta, ymax+delta
    dx, dy = _tick_step(xmax-xmin), _tick_step(ymax-ymin)
    xmin, xmax = floor(xmin/dx)*dx, ceil(xmax/dx)*dx
    ymin, ymax = floor(ymin/dy)*dy, ceil(ymax/dy)*dy

    def x(v):
        return left+(right-left)*(v-xmin)/(xmax-xmin)

    def y(v):
        return bottom-(bottom-top)*(v-ymin)/(ymax-ymin)

    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", version="1.1",
                     viewBox=f"0 0 {width} {height}", width=str(width), height=str(height))
    ET.SubElement(svg, "title").text = title
    _element(svg, "rect", width=width, height=height, fill="#ffffff")
    _text(svg, 32, 40, title, size=23, color=INK, bold=True)
    _text(svg, right, 40, f"{len(curves)} 条曲线   /   {len(ys)} 个有效点", size=17, align="end")
    _text(svg, 32, top-21, "ln(nV)   原表值" if imported else "ln [粒数密度 (mm⁻⁴)]")
    for i in range(round((ymax-ymin)/dy)+1):
        v = ymin+i*dy
        _line(svg, left, y(v), right, y(v), "#dbe3ed")
        _text(svg, left-12, y(v)+5, f"{0 if abs(v)<dy*1e-8 else v:.4g}", align="end")
    for i in range(round((xmax-xmin)/dx)+1):
        v = xmin+i*dx
        _line(svg, x(v), bottom, x(v), bottom+5, GRAY)
        _text(svg, x(v), bottom+27, f"{v:.5g}", align="middle")
    _line(svg, left, top, left, bottom, GRAY)
    _line(svg, left, bottom, right, bottom, GRAY)
    _text(svg, (left+right)/2, height-14, f"粒级中点 ({unit})", align="middle", size=18, color=INK)
    for i, (name, rows) in enumerate(curves):
        color = COLORS[i] if len(curves)>1 else BLUE
        a, b = 36+302*(i%3), 68+(i//3)*30
        _line(svg, a, b-5, a+25, b-5, color, 3)
        _text(svg, a+34, b, f"{i+1:02}  {_abbrev(name)}", size=15)
        segments = []
        dots = []
        draw = False
        for vx, vy, *_ in rows:
            if vy is None:
                draw = False
                continue
            segments.append(f"{'L' if draw else 'M'}{x(vx):.3f} {y(vy):.3f}")
            dots.append((x(vx), y(vy)))
            draw = True
        _element(svg, "path", d=" ".join(segments), id=f"series-{i+1}", fill="none", stroke=color,
                 stroke_width=2, stroke_linejoin="round")
        for px, py in dots:
            _element(svg, "circle", cx=px, cy=py, r=4 if len(rows) < 120 else 1.5, fill=color)
    return ET.tostring(svg, encoding="utf-8", xml_declaration=True)
