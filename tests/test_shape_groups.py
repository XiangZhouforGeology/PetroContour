"""Population-specific stereological correction and independent vector exchange."""

from dataclasses import replace
import csv
import json
import os
from xml.etree import ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image
import pytest
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QFileDialog

from petrocontour.analysis_session import compute_results
from petrocontour.core import Calibration, Polygon, open_image
from petrocontour.csd import calculate_csd
from petrocontour.csd_inputs import from_analysis
from petrocontour.csd_workflow import run_csd_job
from petrocontour.outline_export import EDITABLE, NUMBERED
from petrocontour.project import Project, ResultOptions, load_project, photo_sha256
from petrocontour.project_output import default_directory, save_results
from petrocontour.result_view import ResultDialog
from petrocontour.segmentation import apply_segmentation
from petrocontour.shape_dialog import ShapeGroupDialog
from petrocontour.shape_groups import ShapeGroup, mean_grays
from petrocontour.ui import MainWindow
from petrocontour.vector_input import read_vectors


def box(x, y, w=8, h=6):
    return Polygon(((x, y), (x+w, y), (x+w, y+h), (x, y+h)))


@pytest.fixture
def specimen(tmp_path):
    path = tmp_path / "多灰度.tif"
    size = (144, 96)
    pixels = np.full(size[::-1], 42, dtype=np.uint16)
    p = Project(path, image_size=size, source_size=size, calibration=Calibration(.002, .002, "mm"))
    for i, level in enumerate([700, 700, 1300, 1570, 1700, 2300]):
        x, y = 10+i*20, 20+i*4
        pixels[y:y+6, x:x+8+i] = level
        p.add_grain(box(x, y, 8+i), confirmed=i != 3, category="灰度 A" if i<4 else "辉石")
    p.add_grain(box(0, 0), category="触边")
    Image.fromarray(pixels).save(path)
    p.sha256 = photo_sha256(path)
    p.options = ResultOptions(axes=(1, 2, 3), groups=(
        ShapeGroup("取样", axes=(1, 1, 1), category="灰度 A"),
        ShapeGroup("中灰", axes=(1, 1.5, 3), gray=(1300, 1700)),
        ShapeGroup("手选", axes=(1, 2.5, 4), ids=("G0002", "G0004")),
    ))
    return p


def test_mean_gray_native_depth_holes_fragments_and_roi(specimen):
    p = specimen
    # One mask straddles two levels. Its hole and disconnected part must be respected.
    region = Polygon(box(10,20).points, (box(10,20,4).points,), (box(50,28,8),))
    g = replace(p.grains[0], polygon=region)
    assert mean_grays(p, [g], p.image_size)[g.id] == 1100
    p.roi = box(0, 0, 50, 96)
    assert mean_grays(p, [g], p.image_size)[g.id] == 700
    assert mean_grays(p, [p.grains[-2]], p.image_size) == {}
    p.sha256 = "stale"
    with pytest.raises(ValueError, match="原图已变化"):
        compute_results(p, p.image_size)


def test_distinct_shapes_equal_separate_corrections_on_common_bins(specimen):
    p = specimen
    result = compute_results(p, p.image_size)
    groups = result.metadata["shape_groups"]
    assert [g["ids"] for g in groups] == [
        ["G0001"], ["G0003"], ["G0002", "G0004"], ["G0005", "G0006", "G0007"]]
    assert result.metadata["gray_means"]["G0004"] == 1570
    assert result.metadata["included_count"] == 6 and result.analysis.summary.edge_count == 1
    assert result.metadata["shape_report"] is None
    assert result.metadata["pending_in_scope"] == 1
    data = from_analysis(result.analysis)
    for group in groups:
        sub = replace(data, grains=tuple(g for g in data.grains if g.grain_id in group["ids"]))
        rows, meta = calculate_csd(sub, shape=group["axes"], edges=result.metadata["bin_edges_mm"])
        assert group["metadata"]["model"]["shape"] == meta["model"]["shape"]
        assert group["metadata"]["effective_area_mm2"] == result.metadata["effective_area_mm2"]
        assert group["metadata"]["bin_edges_mm"] == result.metadata["bin_edges_mm"]
        for a, b in zip(rows, group["rows"]):
            for key in ("observed_count", "corrected_per_mm3", "population_density_per_mm4", "modeled_volume_fraction"):
                assert a[key] == pytest.approx(b[key])
    for i, combined in enumerate(result.rows):
        for key in ("observed_count", "corrected_per_mm3", "population_density_per_mm4",
                    "reconstructed_count", "modeled_volume_fraction"):
            assert combined[key] == pytest.approx(sum(g["rows"][i][key] for g in groups))
    assert result.metadata["total_modeled_volume_fraction"] == pytest.approx(sum(
        g["metadata"]["total_modeled_volume_fraction"] for g in groups))
    assert len({g["metadata"]["count_intervals"]["seed"] for g in groups}) == len(groups)
    assert compute_results(p, p.image_size).rows == result.rows
    uniform = compute_results(replace(p, options=replace(p.options, groups=())), p.image_size)
    assert uniform.rows != result.rows and uniform.analysis == result.analysis


def test_scope_auto_fit_unavailable_shape_and_explicit_edges(specimen):
    p = specimen
    p.options = replace(p.options, confirmed_only=True, categories=("灰度 A",), edges=(.01,.018,.020),
                        groups=(ShapeGroup("自动", category="灰度 A"), ShapeGroup("未纳入", ids=("G0004",))))
    result = compute_results(p, p.image_size, bootstrap=0)
    first, empty = result.metadata["shape_groups"]
    assert first["ids"] == ["G0001", "G0002", "G0003"] and not empty["ids"]
    assert first["metadata"]["shape_report"]["n"] == first["metadata"]["included_count"] == 1
    assert first["metadata"]["excluded_above"] == 2 and not empty["rows"]
    assert all(row["lower95_per_mm4"] is None for row in result.rows)
    assert first["rows"] == result.rows
    no_scale = compute_results(replace(p, calibration=None), p.image_size)
    assert not no_scale.rows and "标定" in no_scale.note
    assert no_scale.metadata["shape_groups"][0]["metadata"]["shape_report"]["n"] == 3
    outside = compute_results(replace(p, options=replace(p.options, edges=(3,4,5))), p.image_size)
    assert not outside.rows and not outside.metadata["shape_groups"][0]["metadata"]["shape_report"]


@pytest.mark.parametrize("rules", [
    [dict(name="重复", category="A"), dict(name="重复", category="B")],
    [dict(name="a", category="A"), dict(name="b", category="A")],
    [dict(name="a", ids=["G1"]), dict(name="b", ids=["G2","G1"])],
    [dict(name="a", gray=[0,150]), dict(name="b", gray=[100,200])],
    [dict(name="a", gray=[0,float("nan")])],
    [dict(name="a", category="A", ids=["G1"])],
    [dict(name="a", axes=[1,3,2], category="A")],
    [dict(name="其余颗粒", category="A")],
    [dict(name="abc", extra_key=True)],
])
def test_reject_invalid_groups(rules):
    with pytest.raises(ValueError):
        ResultOptions(groups=rules)


def test_grouped_export_and_project_cli_agree_and_drop_stale_outputs(specimen, tmp_path):
    p = specimen
    im = open_image(p.image_path).image
    folder = save_results(compute_results(p, im.size), im)
    assert load_project(folder/"project.pcproj") == p
    with (folder/"shape_assignments.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len({r["grain_id"] for r in rows}) == 7
    assert (folder/"shape_groups.csv").is_file()
    assert len(list(folder.glob("csd_group_*_curve.svg"))) == 4
    for i in range(1, 5):
        prefix = f"csd_group_{i:03}"
        assert (folder/f"{prefix}_table.csv").exists()
        metadata = json.loads((folder/f"{prefix}_metadata.json").read_text(encoding="utf8"))
        assert metadata["group_number"] == i
    paths = run_csd_job(folder/"project.pcproj", tmp_path/"cli")
    assert paths["table"].read_bytes() == (folder/"csd_table.csv").read_bytes()
    assert paths["group_003_table"].read_bytes() == (folder/"csd_group_003_table.csv").read_bytes()
    p.options = ResultOptions()
    save_results(compute_results(p, im.size), im)
    assert not list(folder.glob("csd_group_*"))
    assert not (folder/"shape_assignments.csv").exists()


@pytest.fixture
def window(specimen):
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.resize(1100, 720)
    w.show()
    specimen.options = ResultOptions()
    w._activate(open_image(specimen.image_path), specimen)
    app.processEvents()
    yield w
    w.dirty = False
    w.close()
    app.processEvents()


def test_manual_class_and_gray_group_editor_drives_table_and_preview(window):
    w = window
    w._select("G0002")
    w._toggle_grain("G0004")
    d = ShapeGroupDialog(w, w, w.project.options, use_selection=True)
    d.categories.click()
    d.low.setText("1300")
    d.high.setText("1700")
    d.add_gray.click()
    assert d.grid.rowCount() == 5
    assert [int(d.grid.item(i,2).text()) for i in range(5)] == [2,1,2,1,1]
    d.grid.cellWidget(0,3).setCurrentIndex(3)
    d.grid.cellWidget(1,3).setCurrentIndex(1)
    d.grid.cellWidget(1,4).setText("2:1:1")
    d.apply.click()
    assert d.error.text()
    d.grid.cellWidget(1,4).setText("1∶1∶2")
    d.apply.click()
    assert d.options.groups[0].axes == (1,2.8,4)
    assert d.options.groups[1].axes == (1,1,2)
    panel = ResultDialog(w, w._results_for(d.options,w))
    panel.show()
    panel.group_picker.setCurrentIndex(1)
    assert panel.particles.model().rowCount() == 2
    assert set(panel.preview._grains) == {"G0002","G0004"}
    panel.group_picker.setCurrentIndex(4)
    assert len(panel.shown_grains)==1 and panel.shown_grains[0].id=="G0007"
    panel.group_picker.setCurrentIndex(1)
    panel._jump(panel.particles.model().index(1,0))
    assert panel.focus_grain=="G0004"
    w._track_project(w.photo.path.with_suffix(".pcproj"))
    assert w.save_current() and load_project(w.project_path).options == d.options
    w.undo()
    assert not w.project.options.groups
    w.redo()
    assert w.project.options.groups==d.options.groups
    d.deleteLater()


def test_manual_groups_follow_split_merge_delete_and_resegmentation(window):
    w = window
    p = w.project
    p.options = ResultOptions(groups=(ShapeGroup("picked", ids=("G0002",)), ShapeGroup("all A",category="灰度 A")))
    w._select("G0002")
    w._start_review_cut()
    w._apply_review_cut(((34,10),(34,46)))
    assert p.options.groups[0].ids == ("G0002","G0008")
    w._apply_review_merge(p.grains[1],p.grains[-1])
    assert p.options.groups[0].ids == ("G0002",)
    w.delete_grain("G0002")
    assert len(p.options.groups)==1 and not p.options.groups[0].ids
    w.undo()
    assert p.options.groups[0].ids==("G0002",)
    updated=apply_segmentation(p,[("灰度 A",box(5,5))],{})
    assert not any(r.ids for r in updated.options.groups)


def test_save_result_flat_svg_independent_text_and_direct_export(window, tmp_path, monkeypatch):
    w = window
    p = w.project
    p.calibration = None
    w._track_project(p.image_path.with_suffix(".pcproj"))
    w.dirty = True
    w.export_btn.click()
    folder = default_directory(w.photo.path)
    assert w._saved_vector==folder/EDITABLE and w.vector_location.isVisible()
    for name, labels in ((EDITABLE,False),(NUMBERED,True)):
        content=(folder/name).read_bytes()
        root=ET.fromstring(content)
        assert QSvgRenderer(content).isValid()
        assert not root.findall(".//{*}g") and not root.findall(".//{*}image")
        paths=root.findall("{*}path")
        assert [path.get("data-grain-id") for path in paths]==[g.id for g in p.grains]
        assert all(path.get("fill")=="none" and path.get("stroke") and path.get("d").endswith(" Z") for path in paths)
        assert len(root.findall("{*}text"))==(len(p.grains) if labels else 0)
        assert read_vectors(content).items==tuple((g.category,g.polygon) for g in p.grains)
    w._remember_vector(folder/NUMBERED)
    target=tmp_path/"selected"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *args:(str(target),""))
    w._save_svg(grains=p.grains[:2],labels=True)
    assert w._saved_vector==target.with_suffix(".svg")
    assert len(ET.parse(w._saved_vector).findall("{*}path"))==2
    assert len(ET.parse(w._saved_vector).findall("{*}text"))==2
