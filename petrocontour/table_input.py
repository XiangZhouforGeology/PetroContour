"""Read measurement values without executing workbook macros or formulas."""

from __future__ import annotations

from contextlib import contextmanager
import csv
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO, StringIO
import math
from pathlib import Path
import re
import unicodedata
from zipfile import ZipFile, BadZipFile

from .csd_inputs import _unit

FORMATS = {".csv", ".tsv", ".txt", ".xls", ".xlsx", ".xlsm"}
EXAMPLE = Path(__file__).with_name("assets") / "measurement-demo.xlsx"
UNITS = ("mm", "um", "cm", "nm", "m", "px")
MAX_BYTES = 64 * 1024 * 1024
MAX_CELLS = 3_000_000


@dataclass(frozen=True)
class RawTable:
    name: str
    path: Path | None
    sheet: str
    digest: str
    rows: tuple[tuple[int, tuple[str, ...]], ...]
    summary: tuple[str, str, str] = ("", "", "")
    decimal_comma: bool = False
    series: str = ""

    @property
    def identity(self):
        return self.digest, self.sheet, self.series

    def headers(self, line):
        if not line:
            width = max(len(row) for _, row in self.rows[:50])
            return tuple(f"第 {i+1} 列" for i in range(width))
        for number, cells in self.rows:
            if number == line:
                # The first ImageJ column can have no heading.
                return cells
        return ()


@dataclass(frozen=True)
class Mapping:
    header: int
    kind: str                 # axes, size, section, or already calculated curve
    value: int = -1
    minor: int = -1
    identifier: int = -1
    status: int = -1
    units: int = -1
    unit: str = ""            # override for unlabelled lengths
    pixel_um: str = ""
    area: str = ""
    area_unit: str = "mm"
    field: str = ""
    area_source: str = ""


def cell(row, column):
    return row[column] if 0 <= column < len(row) else ""


def number(text, comma=False):
    value = text.strip().replace("−", "-")
    if comma and re.fullmatch(r"[+-]?\d*,\d+(?:[Ee][+-]?\d+)?", value):
        value = value.replace(",", ".")
    try:
        x = float(value)
    except (ValueError, OverflowError):
        raise ValueError("缺少数值或格式有误") from None
    if not math.isfinite(x) or x <= 0:
        raise ValueError("须为有限正数")
    return x


def _trim(source):
    result = []
    used = 0
    for line, values in source:
        if len(values) > 1024:
            raise ValueError("工作表超过 1,024 列，请只导出逐颗测量区。")
        row = [str(v).strip() if v is not None else "" for v in values]
        while row and not row[-1]:
            row.pop()
        if not row:
            continue
        used += len(row)
        if used > MAX_CELLS or len(result) >= 250_000:
            raise ValueError("单表超过 25 万行或 300 万个单元格。请拆分数据后导入。")
        result.append((line, tuple(row)))
    if not result:
        raise ValueError("没有可读的数据行。公式列请先在 Excel 中重算并保存。")
    return tuple(result)


def _text(text):
    if "\x00" in text:
        raise ValueError("请检查文本编码或导出为 UTF-8 CSV。")
    text = text.lstrip("\ufeff")
    lines = [line for line in text.splitlines()[:25] if line.strip()]
    if not lines:
        raise ValueError("表格是空的。")
    scores = {sep: sum(sep in s for s in lines) for sep in ("\t", ";", ",")}
    separator = max(scores, key=scores.get)
    csv_rows = csv.reader(StringIO(text, newline=""), delimiter=separator, strict=True)
    try:
        rows = _trim((csv_rows.line_num, row) for row in csv_rows)
    except csv.Error as exc:
        raise ValueError(f"第 {csv_rows.line_num} 行分隔符或引号有误。") from exc
    comma = separator == ";" and any(
        re.fullmatch(r"\d+,\d+", v) for _, cells in rows[:25] for v in cells)
    return rows, comma


def _decode(raw):
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


def pasted_table(text, name="粘贴的测量表"):
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("粘贴内容超过 64 MB，请拆分数据。")
    rows, comma = _text(text)
    return RawTable(name, None, "", sha256(text.encode()).hexdigest(), rows, decimal_comma=comma)


def _file(path):
    path = Path(path)
    if path.suffix.lower() not in FORMATS:
        raise ValueError("请选择 XLSX、XLS、XLSM、CSV、TSV 或 TXT 测量表。")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("单个文件超过 64 MB，请只保存需要的测量区。")
    raw = path.read_bytes()
    if raw.startswith(b"PK") and path.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
        return raw, "xlsx"
    if raw.startswith(b"\xd0\xcf\x11\xe0"):
        return raw, "xls"
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        raise ValueError("无法识别 Excel 工作簿，请检查文件是否损坏或加密。")
    return raw, "text"


@contextmanager
def _workbook(raw, kind):
    if kind == "xlsx":
        from openpyxl import load_workbook
        try:
            with ZipFile(BytesIO(raw)) as archive:
                if sum(f.file_size for f in archive.infolist()) > 512 * 1024**2:
                    raise ValueError("工作簿展开后超过 512 MB，请另存需要的工作表。")
            book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
        except (BadZipFile, KeyError, OSError) as exc:
            raise ValueError("工作簿无法读取，请检查文件或另存为 CSV。") from exc
        try:
            def values(name):
                sheet = book[name]
                # Ignore formatted trailing cells and incorrect used-range metadata.
                sheet.reset_dimensions()
                return enumerate(sheet.values, 1)
            yield tuple(s.title for s in book.worksheets if s.sheet_state == "visible"), values
        finally:
            book.close()
    else:
        import xlrd
        try:
            book = xlrd.open_workbook(file_contents=raw, on_demand=True, ragged_rows=True, logfile=StringIO())
        except xlrd.XLRDError as exc:
            raise ValueError("无法读取此 XLS 工作簿，请另存为 XLSX 或 CSV。") from exc
        try:
            def values(name):
                sheet = book.sheet_by_name(name)
                try:
                    for i in range(sheet.nrows):
                        yield i+1, [c.value if c.ctype in (xlrd.XL_CELL_TEXT, xlrd.XL_CELL_NUMBER)
                                    else "" if c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK)
                                    else "#非数值" for c in sheet.row(i)]
                finally:
                    book.unload_sheet(name)
            yield tuple(book.sheet_names()), values
        finally:
            book.release_resources()


def sheet_names(path):
    raw, kind = _file(path)
    if kind == "text":
        return ()
    with _workbook(raw, kind) as (names, _):
        if not names:
            raise ValueError("没有可用工作表。")
        return names


def _summary(path):
    """Only associate a regional summary with a native particle file."""
    if path.name.casefold() not in {"measurements.csv", "observed_grains.csv", "颗粒测量.csv", "grains.csv"}:
        return "", "", ""
    adjacent = [p for s in ("summary.csv", "区域汇总.csv") if (p := path.with_name(s)).is_file()]
    if len(adjacent) != 1:
        return "", "", ""
    try:
        rows, comma = _text(_decode(_file(adjacent[0])[0]))
        if len(rows) == 2:
            info = dict(zip(rows[0][1], rows[1][1]))
            if info.get("roi_area") and info.get("unit"):
                return str(number(info["roi_area"], comma)), unit_key(info["unit"]), adjacent[0].name
            if info.get("effective_area_mm2"):
                return str(number(info["effective_area_mm2"], comma)), "mm", adjacent[0].name
    except (OSError, ValueError):
        pass
    return "", "", ""


def read_tables(path, sheets=None):
    path = Path(path).resolve()
    raw, kind = _file(path)
    digest = sha256(raw).hexdigest()
    if kind == "text":
        rows, comma = _text(_decode(raw))
        label = path.name
        if path.name.casefold() in {"measurements.csv", "grains.csv", "observed_grains.csv", "merged_measurements.csv"}:
            label = f"{path.parent.name.removesuffix('-PetroContour')} / {path.name}"
        return split_curves(RawTable(label, path, "", digest, rows, _summary(path), comma))
    tables = []
    with _workbook(raw, kind) as (names, values):
        for name in names if sheets is None else sheets:
            if name not in names:
                raise ValueError(f"找不到工作表「{name}」，请重新选择。")
            try:
                rows = _trim(values(name))
            except ValueError as exc:
                raise ValueError(f"工作表「{name}」{exc}") from exc
            label = name if path == EXAMPLE else f"{path.stem} / {name}"
            tables.extend(split_curves(RawTable(label, path, name, digest, rows)))
    return tuple(tables)


def unit_key(value):
    value = unicodedata.normalize("NFKC", value).strip().lower()
    if re.fullmatch(r"(?:平方)?(?:px|pix|pixels?|像素)(?:\^?2)?", value):
        return "px"
    try:
        return _unit(value, area=True)
    except ValueError:
        raise ValueError(f"无法识别单位「{value}」") from None


def unit_text(key):
    return {"um": "µm", "": "原表单位"}.get(key, key)


_SUFFIX = re.compile(
    r"^(.*?)(?:[\s_\-/(\[]+)(平方)?(pixels?|px|pix|m|mm|cm|nm|um|μm|microns?|micromet(?:er|re)s?|"
    r"millimet(?:er|re)s?|微米|毫米|厘米|纳米|米|像素)\s*(?:\^?\s*2)?\s*[\])]*$"
)
_ALIASES = {
    "major": ("major", "majoraxis", "majoraxislength", "majorlength", "axismajorlength", "longaxis",
              "longaxislength", "长轴", "长轴长", "长轴长度", "椭圆长轴", "拟合椭圆长轴", "颗粒长轴", "长径", "长轴直径"),
    "minor": ("minor", "minoraxis", "minoraxislength", "minorlength", "axisminorlength", "shortaxis",
              "shortaxislength", "短轴", "短轴长", "短轴长度", "椭圆短轴", "拟合椭圆短轴", "颗粒短轴", "短径", "短轴直径"),
    "size": ("diameter", "size", "equivalentdiameter", "equivalentdiameterarea", "equivdiameter", "ecd",
             "grainsize", "particlesize", "粒径", "直径", "等效直径", "当量直径", "等效粒径", "等效圆直径", "颗粒直径", "粒度"),
    "section": ("area", "areafilled", "particlearea", "grainarea", "截面积", "颗粒面积", "颗粒截面积", "面积"),
    "roi": ("roiarea", "effectivearea", "analysisarea", "fieldarea", "有效面积", "视野面积",
            "分析面积", "有效分析面积", "分析区面积", "有效区面积", "roi面积"),
    "id": ("id", "grainid", "particleid", "objectnumber", "编号", "序号", "颗粒号", "颗粒编号", "颗粒id"),
    "units": ("unit", "units", "lengthunit", "单位", "长度单位", "粒径单位"),
    "status": ("status", "状态", "颗粒状态", "纳入状态"),
    "midpoint": ("midint", "midpoint", "sizemidpoint", "classmidpoint", "bincenter", "粒级中点", "粒径中点", "中点"),
    "log_density": ("ln(nv)", "lnnv", "lnpopulationdensity", "lnpopulationdensitypermm4", "ln密度",
                    "ln粒数密度", "ln(n)", "lndensity"),
    "series": ("series", "curve", "field", "table", "fieldid", "curveid", "曲线", "组别", "视野编号", "曲线编号", "样品编号"),
}
_KEYS = {word: role for role, words in _ALIASES.items() for word in words}


def header_info(text):
    value = unicodedata.normalize("NFKC", text).lower().strip()
    suffix = _SUFFIX.fullmatch(value)
    key = re.sub(r"[\s_.\-]+", "", suffix[1] if suffix else value)
    return _KEYS.get(key, ""), unit_key(suffix[3]) if suffix else ""


def _auto_header(table):
    best, best_score = None, -1
    for line, row in table.rows[:50]:
        roles = {header_info(c)[0] for c in row} - {""}
        score = len(roles) + 4*("major" in roles) + 3*("minor" in roles) + 2*("size" in roles)
        if score > best_score:
            best, best_score = line, score
        if {"major", "minor"} <= roles or {"midpoint", "log_density"} <= roles:
            best = line
            break
    if best_score == 0:
        n, row = table.rows[0]
        if any(re.fullmatch(r"[+-]?[\d.,]+(?:[eE][+-]?\d+)?", s) for s in row):
            return 0
        return n
    return best


def _guess_area(table, header, cols, headers, length_unit):
    if "roi" not in cols:
        return table.summary
    index = cols["roi"]
    unit = header_info(headers[index])[1] or length_unit
    try:
        values = {number(cell(row, index), table.decimal_comma) for n, row in table.rows
                  if n > header and cell(row, index)}
    except ValueError:
        values = set()
    if len(values) == 1 and unit:
        return str(values.pop()), unit, headers[index]
    return "", "mm", "面积列缺值、单位不明或含多个视野，请核实后填写总面积。"


def split_curves(table):
    """A field identifier splits existing CSD series, never a pooled raw-grain table."""
    if table.series:
        return (table,)
    header = _auto_header(table)
    keys = [header_info(name)[0] for name in table.headers(header)]
    if not {"series", "midpoint", "log_density"} <= set(keys):
        return (table,)
    groups = {}
    position = keys.index("series")
    for line, values in table.rows:
        if line > header:
            key = cell(values, position)
            if not key:
                raise ValueError(f"原表第 {line} 行缺少曲线编号。请补充后再导入。")
            groups.setdefault(key, []).append((line, values))
    if len(groups) < 2:
        return (table,)
    if len(groups) > 100:
        raise ValueError("单表曲线过多，请按曲线编号拆分表格。")
    head = (header, table.headers(header))
    return tuple(replace(table, name=f"{table.name} / {key}", rows=(head, *records), series=key)
                 for key, records in groups.items())


def detect(table, field, header=None):
    header = _auto_header(table) if header is None else header
    headers = table.headers(header)
    parsed = [header_info(c) for c in headers]
    cols = {}
    for i, (role, _) in enumerate(parsed):
        if role:
            cols.setdefault(role, i)
    if headers and not headers[0] and "id" not in cols:
        cols["id"] = 0
    if "midpoint" in cols and "log_density" in cols:
        unit = parsed[cols["midpoint"]][1]
        if "units" in cols:
            units = {cell(row, cols["units"]) for n, row in table.rows if n > header} - {"", "原表单位"}
            units = {unit_key(value) for value in units}
            if len(units) > 1 or (unit and units and unit not in units):
                raise ValueError("同一曲线的粒径单位不一致。请先核实原表。")
            unit = unit or next(iter(units), "")
        return Mapping(header, "curve", cols["midpoint"], cols["log_density"],
                       unit=unit, field=field)
    if "major" in cols and "minor" in cols:
        kind, value = "axes", cols["major"]
    elif "size" in cols or "major" in cols:
        kind, value = "size", cols.get("size", cols.get("major"))
    elif "section" in cols:
        kind, value = "section", cols["section"]
    else:
        kind, value = ("size", 0) if len(headers) == 1 else ("axes", -1)
    unit = parsed[value][1] if value >= 0 else ""
    if not unit and "units" in cols:
        units = {cell(row, cols["units"]) for n, row in table.rows if n > header} - {""}
        if len(units) == 1:
            try:
                unit = unit_key(units.pop())
            except ValueError:
                pass
    area, area_unit, source = _guess_area(table, header, cols, headers, unit)
    return Mapping(header, kind, value, cols.get("minor", -1), cols.get("id", -1),
                   cols.get("status", -1), cols.get("units", -1), unit, area=area,
                   area_unit=area_unit or "mm", field=field, area_source=source)
