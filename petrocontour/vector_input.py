"""Read geometry only. No rendering, file references, scripts or external resources."""

from dataclasses import dataclass
import math
import re

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath, QTransform

from .core import Polygon

MAX_BYTES = 64 * 1024 * 1024
_MAX_POINTS = 4_000_000
_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
_COMMANDS = r"[MmLlHhVvTtQqCcSsAaZz]"


@dataclass(frozen=True)
class VectorInput:
    items: tuple
    size: tuple | None
    open_paths: int = 0
    ignored: int = 0


def _numbers(text):
    if re.sub(_NUMBER, "", text).strip(", \r\n\t"):
        raise ValueError("矢量坐标应使用数值。")
    values = [float(v) for v in re.findall(_NUMBER, text)]
    if any(not math.isfinite(v) for v in values):
        raise ValueError("矢量坐标必须为有限数值。")
    return values


def _transform(text):
    matrix = QTransform()
    while text.strip(", \r\n\t"):
        match = re.match(r"[,\s]*(\w+)\s*\(([^()]*)\)", text)
        if not match:
            raise ValueError("无法解析 SVG 变换。")
        name, args = match.groups()
        values = _numbers(args)
        if name == "translate" and len(values) in (1, 2):
            matrix.translate(values[0], values[1] if len(values) == 2 else 0)
        elif name == "scale" and len(values) in (1, 2):
            matrix.scale(values[0], values[-1])
        elif name == "rotate" and len(values) in (1, 3):
            x, y = values[1:] if len(values) == 3 else (0, 0)
            matrix.translate(x, y).rotate(values[0]).translate(-x, -y)
        elif name == "matrix" and len(values) == 6:
            matrix = QTransform(*values) * matrix
        elif name in ("skewX", "skewY") and len(values) == 1:
            t = math.tan(math.radians(values[0]))
            matrix.shear(t if name == "skewX" else 0, t if name == "skewY" else 0)
        else:
            raise ValueError(f"不支持的 SVG 变换 {name}。请先将变换应用到曲线。")
        text = text[match.end():]
    return matrix


class _Pen:
    """Flatten cubic, quadratic and arc segments at subpixel resolution."""
    def __init__(self, matrix):
        self.matrix = matrix
        self.paths = []
        self.path = None
        self.open_paths = 0

    def moveTo(self, point):
        self.path = QPainterPath(QPointF(*point))

    def lineTo(self, point):
        self.path.lineTo(*point)

    def curveTo(self, a, b, end):
        self.path.cubicTo(QPointF(*a), QPointF(*b), QPointF(*end))

    def qCurveTo(self, a, end):
        self.path.quadTo(QPointF(*a), QPointF(*end))

    def closePath(self):
        self.path.closeSubpath()
        self.endPath()

    def endPath(self):
        if self.path is None or self.path.isEmpty():
            return
        initial = self.path.elementAt(0)
        if self.path.currentPosition() != QPointF(initial.x, initial.y):
            self.open_paths += 1
            return
        points = self.matrix.map(self.path).toSubpathPolygons(QTransform.fromScale(4, 4))
        for poly in points:
            ring = [(p.x()/4, p.y()/4) for p in poly]
            if ring and ring[-1] == ring[0]:
                ring.pop()
            if len(set(ring)) >= 3:
                self.paths.append(tuple(ring))
        self.path = None


def _polygons(paths, part_counts):
    if not paths:
        return ()
    if part_counts:
        # Our SVG compounds retain explicit per-fragment hole ownership.
        counts = [int(n) for n in part_counts.split(",")]
        if sum(counts) != len(paths) or min(counts) < 1:
            raise ValueError("SVG 的轮廓数量与片段记录不符，请清除 data-part-rings 属性后重新导入。")
        start, pieces = 0, []
        for n in counts:
            pieces.append(Polygon(paths[start], paths[start+1:start+n]))
            start += n
        return (Polygon.from_parts(pieces),)
    if len(paths) == 1:
        return (Polygon(paths[0]),)
    if len(paths) > 1024:
        raise ValueError("一个复合路径包含过多子路径，请拆分后导入。")
    # Unrelated paths in one external compound remain separate grains.
    # Nesting depth determines the holes, including islands within holes.
    from .canvas import _path
    curves = [_path(ring) for ring in paths]
    areas = [p.boundingRect().width() * p.boundingRect().height() for p in curves]
    parents, depths, result = {}, {}, {}
    for i in sorted(range(len(paths)), key=lambda j: -areas[j]):
        parent = next((j for j in reversed(parents) if curves[j].contains(curves[i])), None)
        parents[i] = parent
        depths[i] = 0 if parent is None else depths[parent] + 1
        if depths[i] % 2:
            result[parent].append(paths[i])
        else:
            result[i] = []
    return tuple(Polygon(paths[i], holes) for i, holes in result.items())


def _shape(node, kind, matrix):
    def value(key, default="0"):
        return float(node.get(key, default).removesuffix("px"))
    pen = _Pen(matrix)
    if kind == "path":
        d = node.get("d", "")
        if re.sub(f"{_NUMBER}|{_COMMANDS}", "", d).strip(", \r\n\t"):
            raise ValueError("SVG 路径含有不支持的指令。")
        from fontTools.svgLib.path import parse_path

        parse_path(d, pen)
    elif kind in ("polygon", "polyline"):
        points = _numbers(node.get("points", ""))
        if len(points) % 2 or len(points) < 4:
            raise ValueError("轮廓坐标需要成对出现。")
        pen.moveTo(points[:2])
        for i in range(2, len(points), 2):
            pen.lineTo(points[i:i+2])
        if kind == "polygon":
            pen.closePath()
        else:
            pen.endPath()
    else:
        pen.path = QPainterPath()
        if kind == "rect":
            rect = QRectF(value("x"), value("y"), value("width"), value("height"))
            pen.path.addRoundedRect(rect, value("rx", node.get("ry", "0")), value("ry", node.get("rx", "0")))
        else:
            center = QPointF(value("cx"), value("cy"))
            rx, ry = (value("r"), value("r")) if kind == "circle" else (value("rx"), value("ry"))
            pen.path.addEllipse(center, rx, ry)
        pen.closePath()
    return pen


def _line_rings(data):
    """Fast path for the absolute line segments written by contour_svg.

    Any other syntax goes through the regular curve parser. Coordinates
    are still validated by Polygon and the same import budgets apply.
    """
    if not data.startswith("M") or not data.endswith(" Z") or "_" in data:
        return None
    rings = []
    try:
        for text in data[1:-2].split(" Z M"):
            points = []
            for pair in text.split(" L"):
                x, y = pair.split(" ")
                points.append((float(x), float(y)))
            if len(points) < 3 or points[0] == points[-1]:
                return None
            rings.append(points)
    except ValueError:
        return None
    return rings


def read_vectors(data):
    """Import SVG data, SVG path snippets or a two-column pixel-coordinate list."""
    from xml.etree import ElementTree as ET
    from .progress import report

    if len(data) > MAX_BYTES:
        raise ValueError("矢量文件超过 64 MiB，请分批导入。")
    text = data.decode("utf-8-sig").strip() if isinstance(data, bytes) else data.strip()
    if not text or "<!ENTITY" in text.upper() or "\0" in text:
        raise ValueError("需要不含实体声明的 UTF-8 SVG 文件或坐标。")
    try:
        if text.startswith("<"):
            root = ET.fromstring(text)
        elif text[0] in "Mm":
            root = ET.Element("path", d=text)
        else:
            lines = [_numbers(row) for row in text.splitlines() if row.strip()]
            if len(lines) < 3 or any(len(line) != 2 for line in lines):
                raise ValueError("请复制 SVG 或至少三行 X、Y 像素坐标。")
            root = ET.Element("polygon", points=text)
        view = _numbers(root.get("viewBox", ""))
        origin, size = QTransform(), None
        if view:
            if len(view) != 4 or min(view[2:]) <= 0:
                raise ValueError("SVG 画布尺寸无效。")
            origin.translate(-view[0], -view[1])
            size = tuple(view[2:])
        elif root.tag.split("}")[-1] == "svg":
            wh = [root.get(d, "").removesuffix("px") for d in ("width", "height")]
            if all(re.fullmatch(_NUMBER, v) and 0 < float(v) < 1e10 for v in wh):
                size = tuple(map(float, wh))
        items, stack = [], [(root, origin)]
        points = open_paths = ignored = 0
        while stack:
            node, parent = stack.pop()
            kind = node.tag.split("}")[-1]
            if kind in ("defs", "title", "metadata", "desc", "style", "text", "namedview"):
                continue
            style = node.get("style", "").replace(" ", "")
            if node.get("display") == "none" or "display:none" in style or node.get("visibility") == "hidden":
                continue
            if node.get("clip-path") or node.get("mask") or "clip-path:" in style or "transform:" in style:
                raise ValueError("请先展开剪切蒙版或样式变换，转换为实际曲线。")
            matrix = _transform(node.get("transform", "")) * parent
            if kind in ("svg", "g", "a"):
                if kind == "svg" and node is not root:
                    raise ValueError("请将嵌套 SVG 画布展开为普通路径。")
                stack.extend((child, matrix) for child in reversed(node))
                continue
            if kind not in ("path", "polygon", "polyline", "circle", "ellipse", "rect"):
                ignored += 1
                continue
            if len(items) % 1024 == 0:
                report("读取矢量轮廓", len(items), 0)
            parts = node.get("data-part-rings")
            paths = _line_rings(node.get("d", "")) if kind == "path" and parts and matrix.isIdentity() else None
            if paths is None:
                pen = _shape(node, kind, matrix)
                open_paths += pen.open_paths
                paths = pen.paths
            points += sum(len(path) for path in paths)
            if points > _MAX_POINTS:
                raise ValueError("顶点数超过四百万，请分批导入。")
            category = node.get("data-category", "").strip()[:80]
            items.extend((category, p) for p in _polygons(paths, parts))
    except (ET.ParseError, AttributeError, IndexError, TypeError, ArithmeticError, AssertionError) as error:
        raise ValueError("无法读取矢量坐标，请检查 SVG 的路径与变换。") from error
    if not items:
        raise ValueError("未找到闭合轮廓。请先闭合曲线并转为路径，位图、文字和开放线段不作为颗粒。")
    return VectorInput(tuple(items), size, open_paths, ignored)


def position_vectors(vectors, size, scale, offset, category=""):
    """Use one common transformation, preserving the spatial relation of all paths."""
    from .progress import report
    from .raster import accelerator
    from .review_geometry import pixel_area

    def ring(points):
        for x, y in points:
            a, b = x * scale + offset[0], y * scale + offset[1]
            if not (-.001 <= a <= size[0]+.001 and -.001 <= b <= size[1]+.001):
                raise ValueError("有轮廓超出原图。请匹配画布，或调整缩放与位置。")
            yield (min(size[0], max(0., a)), min(size[1], max(0., b)))

    result = []
    identity = scale == 1 and tuple(offset) == (0, 0)
    for index, (name, polygon) in enumerate(vectors.items):
        if index % 512 == 0:
            report("核对轮廓位置", index, len(vectors.items))
        # The integer filler also checks coordinates, canvas bounds and
        # non-empty pixel coverage. Other curves still use the general rule.
        if (identity and accelerator is not None and not polygon.islands and not polygon.holes
                and accelerator.orthogonal(polygon.points, *size, 1048576) is not None):
            result.append((category or name or "导入轮廓", polygon))
            continue
        parts = []
        for part in polygon.parts:
            mapped = Polygon(tuple(ring(part.points)), [tuple(ring(h)) for h in part.holes])
            if not pixel_area(mapped, *size):
                raise ValueError("有轮廓小于有效像素，请放大或修订后导入。")
            parts.append(mapped)
        result.append((category or name or "导入轮廓", Polygon.from_parts(parts)))
    return result
