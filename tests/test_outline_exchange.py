"""Regression checks across review, measurement, project files and editable line work."""

from dataclasses import replace
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
from PIL import Image
import pytest
from PySide6.QtCore import QMimeData

from petrocontour.analysis_session import compute_results
from petrocontour.core import Calibration, Grain, Polygon
from petrocontour.gray_sampling import recognize_grays
from petrocontour.outline_export import contour_svg
from petrocontour.project import Project, ProjectError, export_analysis, load_project, save_project
from petrocontour.project_output import save_results
from petrocontour.review_geometry import (
    add_hole, edit_ring, merge_grains, pixel_area, remove_hole, simplify_polygon,
)
from petrocontour.review_masks import grain_label_mask, review_roi_mask
from petrocontour.rule_split import rectangular_split
from petrocontour.segmentation import segment_samples
from petrocontour.vector_input import position_vectors, read_vectors
from petrocontour.vector_review import clipboard_vectors


def box(x, y, w, h):
    return Polygon(((x, y), (x+w, y), (x+w, y+h), (x, y+h)))


def test_multiple_gray_classes_combine_before_filtering_and_restore_by_name(tmp_path):
    image = np.zeros((12, 21), np.uint16)
    image[2:6, 2:4] = 1280
    image[2:6, 4:6] = 1340
    image[2:6, 6:10] = 1870
    levels = [1280, 1340, 1870]
    match = recognize_grays(image, levels, 4)
    points = [(2, 2), (4, 3), (7, 4)]
    names = ["斜长石", "斜长石", "普通辉石"]
    split, meta = segment_samples(match, points, 12, targets=names)
    assert [name for name, _ in split] == ["斜长石", "普通辉石"]
    assert [pixel_area(p, 21, 12) for _, p in split] == [16, 16]
    assert meta["sample_targets"] == names and meta["levels"] == levels
    only, _ = segment_samples(match, points, 1, selected=1, targets=names)
    assert len(only) == 1 and pixel_area(only[0][1], 21, 12) == 8
    project = Project(tmp_path / "thin.tif", target="斜长石、普通辉石、斜长石", segmentation=meta)
    save_project(tmp_path / "p.pcproj", project)
    restored = load_project(tmp_path / "p.pcproj")
    assert restored.targets == ("斜长石", "普通辉石") and restored.segmentation == meta


def test_multiple_fragments_keep_holes_and_intervening_material_out_of_csd(tmp_path):
    image = Image.new("RGB", (120, 60))
    p = Project(tmp_path / "断开.png", image_size=image.size, calibration=Calibration(1, 1, "µm"))
    image.save(p.image_path)
    first = box(10, 10, 20, 20)
    hole = box(75, 15, 10, 10)
    last = Polygon(box(70, 10, 20, 20).points, [hole.points])
    contour = merge_grains((first, last), *image.size, allow_disjoint=True)
    assert len(contour.parts) == 2 and pixel_area(contour, *image.size) == 700
    p.add_grain(contour, category="斜长石")
    p.add_grain(box(40, 5, 18, 34), category="脉体")
    labels, index = grain_label_mask(*image.size, p.grains, p.roi)
    assert labels[14, 14] == labels[14, 78] == 1
    assert labels[19, 78] == labels[16, 35] == 0 and labels[18, 48] == 2
    assert len(index) == 2
    p.options = replace(p.options, categories=("斜长石",))
    result = compute_results(p, image.size)
    assert len(result.analysis.measurements) == result.metadata["included_count"] == 1
    assert result.analysis.summary.target_area == 700 and result.analysis.summary.complete_count == 1
    assert result.metadata["multipart_grains"] == {"G0001": 2}
    assert result.analysis.measurements[0].centroid_x_px == pytest.approx((20*400+80*300)/700)
    folder = save_results(result, image)
    restored = load_project(folder / "project.pcproj")
    assert restored == p and compute_results(restored, image.size).rows == result.rows
    with Image.open(folder / "segmentation.png") as mask:
        assert np.count_nonzero(np.asarray(mask)) == 700
    for suffix in ("", "-numbered"):
        svg = (folder / f"contours{suffix}.svg").read_bytes()
        root = ET.fromstring(svg)
        assert root.attrib["viewBox"] == "0 0 120 60"
        assert not root.findall(".//{*}image")
        assert len(root.findall(".//{*}path")) == 1
        assert len(root.findall(".//{*}text")) == int(bool(suffix))
        assert read_vectors(svg).items == (("斜长石", contour),)
        with Image.open(folder / f"contours{suffix}.png") as lines:
            assert lines.size == image.size and lines.mode == "RGBA"
            assert lines.getpixel((50, 20))[-1] == lines.getpixel((80, 20))[-1] == 0
            assert lines.getpixel((70, 11))[-1] > 0 and lines.getpixel((75, 18))[-1] > 0
    assert (folder / "contours.png").read_bytes() != (folder / "contours-numbered.png").read_bytes()
    export_analysis(tmp_path / "z.zip", p, image, compute_results(replace(p, options=replace(p.options, categories=())), image.size).analysis)
    with ZipFile(tmp_path / "z.zip") as archive:
        assert len(read_vectors(archive.read("contours.svg")).items) == 2
    data = json.loads((folder / "project.pcproj").read_text(encoding="utf-8"))
    assert data["schema_version"] == 3
    data["schema_version"] = 2
    bad = tmp_path / "incompatible.pcproj"
    bad.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProjectError):
        load_project(bad)


def test_secondary_contour_hole_and_vertex_changes_are_local():
    a, b = box(10, 10, 30, 30), box(60, 10, 30, 30)
    shape = Polygon.from_parts([a, b])
    changed = edit_ring(shape, 1, ((62, 9), *b.points[1:]), 100, 50)
    assert changed.parts[0] == a and changed.parts[1].points[0] == (62, 9)
    hole = box(68, 16, 10, 10)
    with_hole = add_hole(changed, hole, 100, 50)
    assert with_hole.islands[0].holes == (hole.points,)
    assert remove_hole(with_hole, 0) == changed
    assert simplify_polygon(with_hole, 100, 50).parts[0] == a
    with pytest.raises(ValueError):
        edit_ring(shape, 1, ((40, 35), *b.points[1:]), 100, 50)
    with pytest.raises(ValueError):
        edit_ring(shape, 0, (a.points[0], a.points[2], a.points[1], a.points[3]), 100, 50)


def test_square_to_three_equal_laths_and_anisotropic_spacing():
    source = box(10, 10, 90, 90)
    parts = rectangular_split(source, 110, 110)
    assert len(parts) == 3 and [pixel_area(p, 110, 110) for p in parts] == [2700]*3
    assert all(np.ptp(np.array(p.points), axis=0).tolist() == [90, 30] for p in parts)
    parts = rectangular_split(source, 110, 110, angle=90, calibration=Calibration(2, 1, "µm"))
    assert len(parts) == 6 and all(pixel_area(p, 110, 110) == 1350 for p in parts)


@pytest.mark.parametrize("angle", [0, 18, 45, 90, 135, 179.5])
def test_oriented_grid_clips_pixels_once_and_excludes_holes(angle):
    shape = Polygon(((6, 5), (77, 5), (82, 39), (54, 42), (50, 75), (15, 68)), [box(20, 20, 20, 21).points])
    parts = rectangular_split(shape, 90, 80, ratio=3.5, angle=angle, columns=2)
    labels, _ = grain_label_mask(90, 80, [Grain(str(i), p) for i, p in enumerate(parts)], None)
    np.testing.assert_array_equal(labels > 0, review_roi_mask(90, 80, shape))


@pytest.mark.parametrize("settings", [dict(columns=0), dict(ratio=.5), dict(ratio=float("nan")),
                                       dict(angle=float("inf")), dict(columns=100, ratio=100)])
def test_invalid_or_excessive_grid(settings):
    with pytest.raises(ValueError):
        rectangular_split(box(2, 2, 90, 90), 100, 100, **settings)


def test_svg_viewbox_groups_transforms_holes_curves_and_excel_coordinates():
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="10 20 110 80">
    <g transform="translate(10 20)"><g transform="translate(3 5) scale(2)">
    <path d="M0 0H20V20H0Z M5 5h10v10h-10Z"/>
    <path d="M25 2 C25 10 32 10 35 2 Q30 0 25 2 Z"/>
    <circle cx="25" cy="22" r="3"/><path d="M2 3L5 4"/>
    <path d="M35 10a5 5 0 0 1 10 0L35 10Z"/></g></g><text x="0" y="0">id</text></svg>"""
    doc = read_vectors(svg)
    assert len(doc.items) == 4 and doc.open_paths == 1 and doc.size == (110, 80)
    assert pixel_area(doc.items[0][1], 110, 80) == 1200
    assert doc.items[0][1].points[0] == (3., 5.)
    assert all(len(p.points) > 4 for _, p in doc.items[1:])
    assert position_vectors(doc, (220, 180), 2, (1, 2), "斜长石")[0][1].points[0] == (7, 12)
    with pytest.raises(ValueError, match="超出"):
        position_vectors(doc, (10, 10), 1, (0, 0))
    mime = QMimeData()
    mime.setText("2\t2\r\n12\t2\r\n12\t14\r\n2\t14\r\n")
    assert read_vectors(clipboard_vectors(mime)).items[0][1] == box(2, 2, 10, 12)
    mime.setData("image/svg+xml", svg.encode())
    assert read_vectors(clipboard_vectors(mime)) == doc


@pytest.mark.parametrize("text", ["<svg/>", "<svg><path d='M2 2L1 3'/></svg>", "<svg><image/></svg>",
                                  "<svg><path d='M0 0 C2 3'/></svg>", "abc", "<!ENTITY x '1'><svg/>",
                                  "<svg><rect width='22' height='7' mask='url(#x)'/></svg>"])
def test_unsupported_or_malformed_vectors_do_not_generate_grains(text):
    with pytest.raises(ValueError):
        read_vectors(text)


def test_unicode_custom_names_and_fractional_points_survive_svg():
    grains = [Grain('G"&01', box(3.125, 4.375, 11, 8), category="Fe < 2 & Si > 1")]
    svg = contour_svg(grains, (120, 80), labels=True)
    assert read_vectors(svg).items == ((grains[0].category, grains[0].polygon),)
    assert ET.fromstring(svg).find(".//{*}text").text == grains[0].id
