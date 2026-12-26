"""External measurement module. No originals or private workbooks are checked in."""

from dataclasses import replace
from hashlib import sha256
from math import pi
import csv
import json
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from petrocontour.csd import calculate_csd
from petrocontour.csd_inputs import load_table
from petrocontour.table_analysis import InvalidMeasurements, Options, analyze
from petrocontour.table_charts import make_charts
from petrocontour.table_input import EXAMPLE, detect, pasted_table, read_tables, sheet_names
from petrocontour.table_output import destination, export_tables


def source(text, field="A", **changes):
    tab = pasted_table(text, f"表 {field}")
    return tab, replace(detect(tab, field), **changes)


def demo():
    return [(t, detect(t, str(i))) for i, t in enumerate(read_tables(EXAMPLE), 1)]


def test_excel_example_select_sheet_mix_units_and_keep_excluded_line_numbers():
    assert sheet_names(EXAMPLE) == ("模拟视野 A", "模拟视野 B")
    assert len(read_tables(EXAMPLE, ["模拟视野 B"])) == 1
    result = analyze(demo())
    assert [d.count for d in result.distributions] == [240, 112, 128]
    assert [p.row for p in result.omitted] == [114, 115, 116, 130, 131]
    assert all(not x.invalid for x in result.omitted)
    assert result.area_mm2 == 4
    assert result.grains[0].value == pytest.approx(.01221)
    assert result.grains[112].value == .02525
    assert result.total.p50 == pytest.approx(56.84)
    assert sum(n for _, _, n in result.histogram) == 240
    assert sum(r["observed_count"] for r in result.csd_rows) == 240
    assert result.total.steps[-1][1] == 240
    assert len({g.identifier for g in result.grains}) < len(result.grains)  # per-field IDs can recur


@pytest.mark.parametrize("encoding,name", [("utf-16", "IJ.xls"), ("utf-8-sig", "Results.tsv"), ("gb18030", "结果.txt")])
def test_tabular_text_encodings_units_and_header_offset(tmp_path, encoding, name):
    file = tmp_path/name
    file.write_text("测量结果\n\n\tMajor axis (um)\tMinor axis (um)\tArea\n1\t250\t150\t21000\n",
                    encoding=encoding)
    assert sheet_names(file) == ()
    tab, = read_tables(file)
    m = detect(tab, "A")
    assert (m.header, m.value, m.minor, m.identifier) == (3, 1, 2, 0)
    result = analyze([(tab, m)])
    assert result.grains[0].identifier == "1" and result.grains[0].row == 4
    assert result.grains[0].value == .25
    assert not result.csd_rows and result.area_mm2 is None


def test_semicolon_decimal_comma_and_quoted_id():
    tab, m = source('ID;长轴（毫米）;短轴（毫米）;有效面积 (mm²)\n"a;b";0,75;0,25;2,5')
    result = analyze([(tab, m)])
    assert (result.grains[0].identifier, result.area_mm2) == ("a;b", 2.5)
    assert result.grains[0].value == .75


def test_clipboard_without_headers_and_manual_mapping_keeps_first_particle():
    tab, m = source("0.1\tA\t0.2\n0.2\tB\t0.3", identifier=1, value=2, minor=0, unit="mm", area="3")
    assert m.header == 0
    r = analyze([(tab, m)], Options(minor=True, display_unit="mm", axes=(1, 2, 3)))
    assert r.total.count == 2 and r.total.p50 == pytest.approx(.15)
    assert r.metadata["model"]["shape"] == pytest.approx([1/3, 2/3, 1])
    assert r.metric == "短轴"


def test_override_unusual_columns_and_multiple_rows_of_notes():
    tab, m = source("报告\n测量结果\n原编号,L,W\n1,.8,.4\n2,.9,.4")
    m = replace(detect(tab, "A", 3), identifier=0, value=1, minor=2, unit="mm")
    r = analyze([(tab, m)])
    assert r.total.count == 2 and r.grains[0].row == 4
    with pytest.raises(ValueError, match="不同的数据列"):
        analyze([(tab, replace(m, value=2))])


def test_single_diameter_or_section_area_never_invents_axes():
    single = source("颗粒编号,等效直径(µm)\n01,10\n02,10\n03,20\n04,50", area="1.5")
    r = analyze([single])
    assert not r.csd_rows and r.total.p50 == 15 and r.total.p90 == pytest.approx(41)
    assert r.total.steps == ((10, 2), (20, 3), (50, 4))
    area = source(f"颗粒面积 (μm²)\n{pi*25}")
    a = analyze([area])
    assert a.total.p50 == pytest.approx(10)
    assert a.metric == "等效直径" and a.area_mm2 is None
    assert len(a.histogram) == 1 and a.histogram[0][2] == 1
    with pytest.raises(ValueError, match="短轴"):
        analyze([single], Options(minor=True))
    with pytest.raises(ValueError, match="口径"):
        analyze([single, demo()[0]])


def test_raw_values_allowed_for_2d_but_ambiguous_units_cannot_be_pooled():
    raw = source("Major,Minor\n4,2\n5,3")
    r = analyze([raw])
    assert r.unit == "" and r.total.p50 == 4.5 and not r.csd_rows
    with pytest.raises(ValueError, match="量纲"):
        analyze([raw, source("Major,Minor\n8,6", "B")])
    with pytest.raises(ValueError, match="量纲"):
        analyze([source("major_px,minor_px\n8,6"), demo()[1]])
    with pytest.raises(ValueError, match="单位"):
        analyze([source("major_mm,minor_um\n5,3")])


def test_native_measurement_sidecar_physical_units_and_empty_edge(tmp_path):
    path = tmp_path / "measurements.csv"
    path.write_text("grain_id,status,unit,major,minor,area\nG1,edge,um,,,40\nG2,complete,um,40,10,210\n")
    (tmp_path/"summary.csv").write_text("unit,roi_area,target_area\num,1512000,250\n")
    tab, = read_tables(path)
    m = detect(tab, "B")
    result = analyze([(tab, m)])
    assert result.area_mm2 == pytest.approx(1.512) == load_table(path).effective_area_mm2
    assert result.total.count == 1 and result.omitted[0].reason == "触边"


def test_pixel_calibration_and_area_are_applied_to_different_powers():
    raw = source("grain_id,major_px,minor_px,area_px2\nP1,40,20,101", area="500000", area_unit="px")
    assert not analyze([raw]).csd_rows
    tab, config = raw
    result = analyze([(tab, replace(config, pixel_um="2"))])
    assert result.total.p50 == 80
    assert result.area_mm2 == 2
    assert result.grains[0].minor == .04


def test_independent_fields_and_manual_union_close_against_pooled_analysis():
    left = source("ID,Major,Minor,Unit\n1,50,35,um\n2,200,90,um", "A", area="2")
    right = source("ID,Major,Minor,Unit\n1,0.15,0.10,mm\n2,0.25,0.17,mm", "B", area="3")
    o = Options(edges=(0, .12, .23, .4), axes=(1, 1, 1))
    result = analyze([left, right], o)
    assert result.area_mm2 == 5 and result.total.count == 4
    assert [r["observed_count"] for r in result.csd_rows] == [1, 2, 1]
    np.testing.assert_allclose([r["observed_per_mm2"] for r in result.csd_rows], [.2, .4, .2])
    specified = analyze([left, right], replace(o, area_mode="total", total_mm2=4.5))
    assert specified.area_mm2 == 4.5
    np.testing.assert_allclose([r["observed_per_mm2"] for r in specified.csd_rows], [1/4.5, 2/4.5, 1/4.5])
    with pytest.raises(ValueError, match="有效总面积"):
        analyze([left], Options(area_mode="total", total_mm2=float("nan")))


def test_shared_field_counts_area_once_and_rejects_conflicts():
    a = source("ID,长轴(mm),短轴(mm)\nG1,1,.8", "A", area="2")
    b = source("ID,长轴(mm),短轴(mm)\nG2,2,1", "B", area="2000000", area_unit="um")
    assert analyze([a, b], Options(area_mode="shared")).area_mm2 == pytest.approx(2)
    b = (b[0], replace(b[1], field="A", area=""))
    assert analyze([a, b]).area_mm2 == 2
    with pytest.raises(ValueError, match="不一致"):
        analyze([a, (b[0], replace(b[1], area="7"))])


def test_status_filter_collision_and_explicit_invalid_exclusion():
    a = source("id,status,major_mm,minor_mm\nG1,complete,1,.5\nG2,edge,,\nG3,complete,2,.5")
    b = source("id,status,major_mm,minor_mm\nG1,complete,1,.5\nG4,pending,,\nG5,complete,1,2\n"
               "G6,complete,NaN,7\nG7,?,1,1\nG8,complete,2,1")
    with pytest.raises(InvalidMeasurements) as caught:
        analyze([a, b])
    assert [r.row for r in caught.value.issues if r.invalid] == [2, 4, 5, 6]
    r = analyze([a, b], Options(skip_errors=True))
    assert len(r.omitted) == 6 and len(r.grains) == 3
    assert "重复" in r.omitted[1].reason
    with pytest.raises(ValueError, match="完全相同"):
        analyze([a, a])

def test_export_editable_curves_and_reread_all_numbers(tmp_path):
    result = analyze(demo())
    out = export_tables(result, tmp_path/"result")
    metadata = json.loads((out/"table_analysis.json").read_text("utf-8"))
    assert metadata["effective_area_mm2"] == 4
    assert metadata["inputs"][1]["sheet"] == "模拟视野 B"
    assert metadata["inputs"][0]["sha256"] == sha256(EXAMPLE.read_bytes()).hexdigest()
    observed = load_table(out/"merged_measurements.csv")
    assert calculate_csd(observed)[0] == result.csd_rows
    merged, = read_tables(out/"merged_measurements.csv")
    reread = analyze([(merged, detect(merged, "A"))])
    assert reread.csd_rows == result.csd_rows
    assert reread.histogram == result.histogram
    assert len(list(out.glob("*.svg"))) == 5
    for svg in out.glob("*.svg"):
        root = ET.parse(svg).getroot()
        assert root.findall(".//{*}text") and not root.findall(".//{*}image")
    with (out/"excluded_rows.csv").open(encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 5
    assert len(ET.fromstring(make_charts(result)["comparison"]).findall("{*}path")) == 2


def test_recalculation_removes_old_csd_only_and_sanitizes_formula_ids(tmp_path):
    t, m = source("ID,major_mm,minor_mm\n=cmd,3,1\n+10,2,1", area="7")
    out = export_tables(analyze([(t, m)]), tmp_path/"saved")
    data = (out/"merged_measurements.csv").read_text("utf-8-sig")
    assert "'=cmd" in data and "'+10" in data
    user = out/"keep.md"
    user.write_text("mine")
    assert (out/"csd_table.csv").exists()
    export_tables(analyze([(t, replace(m, area=""))]), out)
    assert not (out/"csd_table.csv").exists() and not (out/"csd_curve.svg").exists()
    assert user.read_text() == "mine"
    with pytest.raises(ValueError):
        export_tables(analyze(demo()), out)


def test_export_reuses_same_selection_and_preserves_sibling_results(tmp_path):
    both = analyze(demo())
    first = analyze(demo()[:1])
    unrelated = destination(both, tmp_path)
    unrelated.mkdir()
    (unrelated/"笔记.txt").write_text("keep")
    folder = destination(both, tmp_path)
    assert folder != unrelated
    export_tables(both, folder)
    assert destination(both, tmp_path) == folder
    separate = destination(first, tmp_path)
    assert separate not in (unrelated, folder)
    export_tables(first, separate)
    assert destination(first, tmp_path) == separate
    assert (unrelated/"笔记.txt").read_text() == "keep"
    assert (folder/"csd_by_field.csv").exists()
    assert not (separate/"csd_by_field.csv").exists()


def test_reject_changed_source_and_mixed_units(tmp_path):
    file = tmp_path/"grains.csv"
    file.write_text("major,minor,unit\n30,10,um\n0.04,0.02,mm")
    tab, = read_tables(file)
    result = analyze([(tab, detect(tab, "a"))])
    assert result.total.p50 == pytest.approx(35)
    file.write_text("changed")
    with pytest.raises(ValueError, match="已修改"):
        export_tables(result, tmp_path/"out")


def test_direct_csd_preserves_log_zero_negative_and_over_gaps(tmp_path):
    t = source("sample\nnotes\nMid-Int,Ln(nV),Min,Max\n0.8,-1,-2,0\n0.4,Over,,\n0.2,0,-3,1\n0.1,2,1,3")
    assert t[1].header == 3 and t[1].kind == "curve"
    original = analyze([t])
    assert [(p[0], p[1]) for p in original.curves[0][1]] == [(.1, 2), (.2, 0), (.4, None), (.8, -1)]
    assert len(original.omitted) == 1 and not original.omitted[0].invalid
    curve = ET.fromstring(make_charts(original)["curves"])
    assert len(curve.findall("{*}circle")) == 3
    assert curve.find("{*}path").get("d").count("M") == 2
    folder = export_tables(original, tmp_path/"direct")
    assert (folder/"原表CSD曲线.svg").exists()
    assert not (folder/"merged_measurements.csv").exists()
    assert not (folder/"csd_table.csv").exists()


def test_csd_curve_overlays_require_consistent_units_and_data_type():
    a = source("midpoint_mm,ln_population_density\n1,0\n2,4")
    b = source("midpoint_um,ln_population_density\n1,4\n2,-3")
    with pytest.raises(ValueError, match="单位"):
        analyze([a, b])
    with pytest.raises(ValueError, match="同一种数据"):
        analyze([a, demo()[0]])
    with pytest.raises(InvalidMeasurements):
        analyze([source("Mid-Int,Ln(nV)\n1,3\n1,6")])
    with pytest.raises(ValueError, match="没有可用"):
        analyze([source("Mid-Int,Ln(nV)\n1,Over\n2,")])


def test_per_field_csd_overlay_preserves_independent_denominators_and_round_trip(tmp_path):
    result = analyze(demo())
    assert len(result.field_curves) == 2
    for (label, rows), (tab, m) in zip(result.field_curves, demo()):
        actual = analyze([(tab, m)], Options(axes=result.metadata["model"]["shape"],
                                              edges=result.metadata["bin_edges_mm"]))
        assert [p[3] for p in rows] == [p["population_density_per_mm4"] for p in actual.csd_rows]
    folder = export_tables(result, tmp_path/"results")
    assert len(read_tables(folder/"merged_measurements.csv")) == 1

    def read(path):
        return analyze([(tab, detect(tab, str(i))) for i, tab in enumerate(read_tables(path))])

    overlay = read(folder/"csd_by_field.csv")
    assert len(overlay.curves) == 2 and overlay.unit == "mm"
    saved = export_tables(overlay, tmp_path/"overlay")
    again = read(saved/"imported_csd_points.csv")
    for output in (overlay, again):
        assert [[p[:2] for p in points] for _, points in output.curves] == [
            [p[:2] for p in rows] for _, rows in result.field_curves]
    assert not analyze(demo(), Options(area_mode="total", total_mm2=4)).field_curves
