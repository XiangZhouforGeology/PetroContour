"""Versioned, atomically saved records for a single oriented source photo."""

from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .core import Calibration, Grain, Polygon, draw_overlay, write_measurements, write_summary
from .outline_export import write_contours
from .review_areas import ReviewAreas
from .shape_groups import checked_axes, checked_groups


class ProjectError(ValueError):
    """The project file cannot be opened or contains invalid data."""


@dataclass(frozen=True)
class ResultOptions:
    categories: tuple[str, ...] = ()  # Empty means all, including new categories.
    confirmed_only: bool = False
    axes: tuple[float, ...] = ()  # Empty means fit the population.
    bins: int = 4
    edges: tuple[float, ...] = ()
    groups: tuple = ()

    def __post_init__(self):
        if (not isinstance(self.categories, (tuple, list))
                or any(not isinstance(v, str) or not v.strip() for v in self.categories)
                or type(self.confirmed_only) is not bool or type(self.bins) is not int or not 1 <= self.bins <= 16):
            raise ProjectError("项目中的计算范围或分档无效。")
        try:
            object.__setattr__(self, "axes", checked_axes(self.axes))
            object.__setattr__(self, "groups", checked_groups(self.groups))
        except (ValueError, TypeError) as error:
            raise ProjectError(str(error)) from error
        object.__setattr__(self, "categories", tuple(dict.fromkeys(self.categories)))
        if not isinstance(self.edges, (list, tuple)):
            raise ProjectError("固定分档需要一组毫米数值。")
        if self.edges:
            from .csd import _checked_edges

            _checked_edges(self.edges)
        object.__setattr__(self, "edges", tuple(map(float, self.edges)))


def target_names(text):
    """Keep single-target projects readable and preserve the researcher's ordering."""
    return tuple(dict.fromkeys(name.strip() for name in text.split("、") if name.strip()))


@dataclass
class Project:
    image_path: Path
    sha256: str = ""
    image_size: tuple = ()
    source_size: tuple = ()
    orientation: int = 1
    specimen: str = ""
    target: str = ""
    illumination: str = ""
    notes: str = ""
    roi: Polygon | None = None
    grains: list[Grain] = field(default_factory=list)
    calibration: Calibration | None = None
    calibration_line: tuple | None = None
    next_id: int = 1
    options: ResultOptions = field(default_factory=ResultOptions)
    segmentation: dict = field(default_factory=dict)
    review_areas: ReviewAreas = field(default_factory=ReviewAreas)

    def __post_init__(self):
        # Match load_project even when Windows supplied an 8.3 alias or the caller changes cwd.
        self.image_path = Path(self.image_path).resolve()

    @property
    def targets(self):
        return target_names(self.target)

    def add_grain(self, polygon: Polygon, confirmed: bool = True, *, category="未分类", review_note="") -> Grain:
        grain = Grain(f"G{self.next_id:04d}", polygon, confirmed, category=category, review_note=review_note)
        self.next_id += 1
        self.grains.append(grain)
        return grain


def photo_sha256(path: Path) -> str:
    import hashlib

    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _polygon_dict(polygon):
    if polygon is None:
        return None
    data = {"points": polygon.points, "holes": polygon.holes}
    if polygon.islands:
        data["islands"] = [_polygon_dict(part) for part in polygon.islands]
    return data


def _grain_record(grain):
    return {
        "id": grain.id, "polygon": _polygon_dict(grain.polygon), "confirmed": grain.confirmed,
        "review_flagged": grain.review_flagged, "review_note": grain.review_note,
        "category": grain.category,
    }


def save_project(path: Path, project: Project, *, destination_dir=None, create_only=False) -> None:
    if create_only and (path.is_symlink() or path.exists()):
        raise FileExistsError(path)
    path = path.resolve()
    # Staged output is moved to its final directory after writing. Normalize both
    # sides before relpath so an alias does not turn a sibling into a machine-specific path.
    parent = Path(destination_dir).resolve() if destination_dir is not None else path.parent
    try:
        image_path = os.path.relpath(project.image_path.resolve(), parent)
    except ValueError:
        image_path = str(project.image_path.resolve())
    calibration = project.calibration
    record = {
        # Old readers must never silently lose all but the first fragment.
        "schema_version": 3 if any(g.polygon.islands for g in project.grains) else 2,
        "options": asdict(project.options),
        "segmentation": project.segmentation,
        "image": {
            "path": image_path,
            "sha256": project.sha256,
            "oriented_size": project.image_size,
            "source_size": project.source_size,
            "exif_orientation": project.orientation,
        },
        "specimen": project.specimen,
        "target": project.target,
        "illumination": project.illumination,
        "notes": project.notes,
        "roi": _polygon_dict(project.roi),
        "calibration": (
            {
                "x_per_pixel": calibration.x_per_pixel,
                "y_per_pixel": calibration.y_per_pixel,
                "unit": calibration.unit,
                "line": project.calibration_line,
            } if calibration else None
        ),
        "next_id": project.next_id,
    }
    if project.review_areas.regions:
        record["review_areas"] = asdict(project.review_areas)
    if not project.options.groups:
        record["options"].pop("groups")
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".petrocontour-", delete=False
        ) as file:
            temporary = Path(file.name)
            # Encode one particle at a time. The fast JSON encoder never has
            # to allocate a string for the full collection of vertices.
            encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            file.write(encoder.encode(record)[:-1])
            file.write(',"grains":[')
            for index, grain in enumerate(project.grains):
                if index:
                    file.write(",")
                file.write(encoder.encode(_grain_record(grain)))
            file.write("]}\n")
            file.flush()
            os.fsync(file.fileno())
        if not create_only:
            temporary.replace(path)
        elif os.name == "nt":
            # Windows rename is atomic and refuses to replace a file another window created.
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _points(vertices, minimum=3):
    points = tuple((float(x), float(y)) for x, y in vertices)
    if len(points) < minimum or any(not math.isfinite(v) for p in points for v in p):
        raise ProjectError("轮廓或标定线坐标无效。")
    return points


def _polygon(record, *, multipart=False):
    if record is None:
        return None
    extra = record.get("islands", [])
    if not isinstance(extra, list) or (extra and not multipart):
        raise ProjectError("此处不支持分离片段。")
    # Polygon already normalizes and validates every vertex, including holes.
    return Polygon(record["points"], record.get("holes", ()),
                   tuple(_polygon(part) for part in extra))


def _decode_grain(item, version):
    polygon = _polygon(item["polygon"], multipart=version >= 3)
    confirmed = item.get("confirmed", True)
    if polygon is None or type(confirmed) is not bool:
        raise ProjectError("项目中有无效的颗粒记录。")
    return Grain(item["id"], polygon, confirmed, review_flagged=item.get("review_flagged", False),
                 review_note=item.get("review_note", ""), category=item.get("category", "未分类"))


def _compact_record(text, decoder):
    """Decode the writer's trailing particle array one object at a time.

    Hand all other layouts back to the standard JSON decoder. In particular
    do not assume a match inside nested metadata is a top-level array.
    """
    marker = ',"grains":['
    start = text.find(marker)
    if start < 0 or not text.endswith("]}\n"):
        return None
    try:
        header = decoder.decode(text[:start] + "}")
    except json.JSONDecodeError:
        return None
    if not isinstance(header, dict) or header.get("schema_version") not in (1, 2, 3):
        return None
    index, stop = start + len(marker), len(text) - 3
    grains = []
    while index < stop:
        if text[index] != "{":
            return None
        item, index = decoder.raw_decode(text, index)
        grains.append(_decode_grain(item, header["schema_version"]))
        if index == stop:
            break
        if index >= stop - 1 or text[index] != ",":
            return None
        index += 1
    return header, grains


def _read_record(path):
    # Each trace can repeat the same pixel coordinates millions of times.
    # Share exact JSON numbers only within this read. A Python number hook
    # also lets the GUI run during long calls to the JSON decoder.
    numbers = {}

    def number(text):
        value = numbers.get(text)
        if value is None:
            value = float(text)
            if len(numbers) < 32_768 and len(text) <= 24:
                numbers[text] = value
        return value

    text = path.read_text(encoding="utf-8-sig")
    decoder = json.JSONDecoder(parse_float=number)
    if len(text) >= 64 * 1024:
        compact = _compact_record(text, decoder)
        if compact is not None:
            return compact
    record = decoder.decode(text)
    items = record.pop("grains", [])
    if not isinstance(items, list):
        raise ProjectError("项目中的颗粒列表无效。")
    grains = []
    for index, item in enumerate(items):
        items[index] = None
        grains.append(_decode_grain(item, record["schema_version"]))
    return record, grains


def load_project(path: Path) -> Project:
    try:
        record, grains = _read_record(path)
        if record["schema_version"] not in (1, 2, 3):
            raise ProjectError("此项目版本无法由当前 PetroContour 打开。")
        if not isinstance(record.get("segmentation", {}), dict):
            raise ProjectError("项目中的分割参数无效。")
        settings = record.get("segmentation", {})
        if "excluded_by_capacity" in settings:
            for name in ("min_area_px", "initial_min_area_px", "excluded_by_capacity"):
                if type(settings.get(name)) is not int or settings[name] < 1:
                    raise ProjectError("项目中的自动分割面积与排除数量无效。")
        image = record["image"]
        source = (path.resolve().parent / image["path"]).resolve()
        oriented_size = tuple(image.get("oriented_size", ()))
        source_size = tuple(image.get("source_size", ()))
        for size in (oriented_size, source_size):
            if size and (len(size) != 2 or any(type(n) is not int or n < 1 for n in size)):
                raise ProjectError("项目中的原图尺寸无效。")
        orientation = int(image.get("exif_orientation", 1))
        if not 1 <= orientation <= 8:
            raise ProjectError("项目中的图像方向无效。")
        project = Project(
            image_path=source, sha256=str(image.get("sha256", "")), image_size=oriented_size,
            source_size=source_size, orientation=orientation, specimen=str(record.get("specimen", "")),
            target=str(record.get("target", "")), illumination=str(record.get("illumination", "")),
            notes=str(record.get("notes", "")), roi=_polygon(record.get("roi")),
            options=ResultOptions(**record.get("options", {"confirmed_only": True})),
            segmentation=record.get("segmentation", {}),
            review_areas=ReviewAreas.from_record(record.get("review_areas", {}), oriented_size),
        )
        identifiers = {grain.id for grain in grains}
        if len(identifiers) != len(grains):
            raise ProjectError("项目中有无效或重复的颗粒编号。")
        project.grains = grains
        existing_ids = (int(key[1:]) for key in identifiers if key.startswith("G") and key[1:].isdigit())
        project.next_id = max(1, int(record.get("next_id", 1)), max(existing_ids, default=0) + 1)
        data = record.get("calibration")
        if data is not None:
            project.calibration = Calibration(float(data["x_per_pixel"]), float(data["y_per_pixel"]), data["unit"])
            if data.get("line"):
                project.calibration_line = _points(data["line"], minimum=2)
                if len(project.calibration_line) != 2:
                    raise ProjectError("项目中的标定线需要两个端点。")
        return project
    except ProjectError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ProjectError(f"无法读取项目：{error}") from error


def export_analysis(path, project, image, analysis):
    from zipfile import ZIP_DEFLATED, ZipFile

    path = Path(path).resolve()
    with TemporaryDirectory(prefix=".petrocontour-export-", dir=path.parent) as directory:
        folder = Path(directory)
        write_measurements(folder / "颗粒测量.csv", analysis)
        write_summary(folder / "区域汇总.csv", analysis)
        for name, labels in (("轮廓叠加.png", True), ("轮廓叠加-无编号.png", False)):
            with draw_overlay(image, project.grains, project.roi, analysis, labels=labels) as overlay:
                overlay.save(folder / name)
        write_contours(folder, (g for g in project.grains if g.confirmed), image.size)
        calibration = project.calibration
        provenance = {
            "schema_version": 2 if any(g.polygon.islands for g in project.grains) else 1,
            "coordinate_space": "EXIF-oriented source image pixel edges, origin top left",
            "angle_convention": "clockwise from +x, axial angle in [0, 180)",
            "size_definition": "equal-area ellipse from filled-region second moments",
            "source_image": project.image_path.name,
            "source_sha256": project.sha256,
            "oriented_size": project.image_size,
            "source_size": project.source_size,
            "exif_orientation": project.orientation,
            "specimen": project.specimen,
            "target": project.target,
            "illumination": project.illumination,
            "notes": project.notes,
            "calibration": (
                {"unit": calibration.unit, "x_per_pixel": calibration.x_per_pixel,
                 "y_per_pixel": calibration.y_per_pixel, "line": project.calibration_line}
                if calibration else None
            ),
            "roi": _polygon_dict(project.roi),
            "grains": [_grain_record(grain) for grain in project.grains],
        }
        info = folder / "轮廓与分析元数据.json"
        info.write_text(json.dumps(provenance, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        archive = folder / "results.zip"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=3) as output:
            for file in sorted(folder.iterdir()):
                if file != archive:
                    output.write(file, file.name)
        archive.replace(path)
