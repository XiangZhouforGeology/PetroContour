import csv
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
import pytest

from petrocontour.cli import main
from petrocontour.csd import calculate_csd, fit_shape, section_kernel, unfold
from petrocontour.csd_inputs import CSDInput, SizeRecord
from petrocontour.csd_workflow import run_csd_job


def specimen(length_scale=1.0):
    lengths = [0.72] * 19 + [1.32] * 17 + [2.26] * 11 + [3.03] * 8
    grains = tuple(SizeRecord(f"G{i}", length_scale * value, length_scale * value * 0.83)
                   for i, value in enumerate(lengths))
    return CSDInput(grains, 20 * length_scale ** 2, "Test specimen", "generated")


def test_sphere_kernel_matches_closed_form_area_and_exact_mixture():
    kernel = section_kernel([0, 1, 2], (1, 1, 1))
    # Intersections per area in first class from D∈[1,2], uniformly weighted.
    in_large_bin = (2 * math.sqrt(3) - math.acosh(2)) / 2
    assert np.allclose(kernel, [[0.5, 1.5 - in_large_bin], [0, in_large_bin]])
    original_counts_per_mm3 = np.array([20, 12])
    corrected, clipped = unfold(kernel @ original_counts_per_mm3, kernel)
    assert corrected == pytest.approx(original_counts_per_mm3)
    assert not clipped.any()


def test_ellipsoid_kernel_matches_independent_random_sections():
    # The present numerical kernel integrates the offsets analytically.
    # Instead, sample offsets and use a direct central section eigensolve.
    rng = np.random.default_rng(3103)
    n = 40_000
    unit_normals = rng.normal(size=(n, 3))
    unit_normals /= np.linalg.norm(unit_normals, axis=1)[:, None]
    axis = np.array((0.5, 0.8, 1.0))
    tangent = np.cross(unit_normals, [0.0, 0.0, 1.0])
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    reference = np.transpose(np.stack([tangent, np.cross(unit_normals, tangent)], axis=1), (0, 2, 1))
    restricted = np.swapaxes(reference, 1, 2) @ (reference / axis[None, :, None] ** 2)
    central_diameter = 1 / np.sqrt(np.linalg.eigvalsh(restricted)[:, 0])
    diameter = rng.uniform(1, 2, size=n)
    offset = rng.uniform(-1, 1, size=n)
    sections = diameter * central_diameter * np.sqrt(1 - offset ** 2)
    height = diameter * np.linalg.norm(unit_normals * axis, axis=1)
    simulated = np.histogram(sections, [0, 1, 2], weights=height)[0] / n
    assert section_kernel([0, 1, 2], axis)[:, 1] == pytest.approx(simulated, abs=0.012)


def test_dimensional_scaling_laws_for_density_and_reconstruction():
    rows, first = calculate_csd(specimen(), shape=(0.5, 0.8, 1.0), edges=[0.5, 1, 2, 3, 4], bootstrap=0)
    scaled_rows, second = calculate_csd(specimen(2), shape=(0.5, 0.8, 1.0),
                                        edges=[1, 2, 4, 6, 8], bootstrap=0)
    for old, new in zip(rows, scaled_rows):
        assert new["population_density_per_mm4"] == pytest.approx(old["population_density_per_mm4"] / 16)
        assert new["corrected_per_mm3"] == pytest.approx(old["corrected_per_mm3"] / 8)
        assert new["reconstructed_count"] == pytest.approx(old["reconstructed_count"])
    assert second["total_modeled_volume_fraction"] == pytest.approx(first["total_modeled_volume_fraction"])


def test_circular_shape_and_overcorrected_bins_are_explicit():
    assert fit_shape(np.ones(17))[0] == (1.0, 1.0, 1.0)
    data = CSDInput(tuple(SizeRecord(f"G{i}", 1.8, 1.8) for i in range(17)), 1.0, "S", "test")
    rows, meta = calculate_csd(data, shape="sphere", edges=[0, 1, 2])
    assert rows[0]["status"] == "overcorrected"
    assert rows[0]["observed_count"] == 0
    assert rows[0]["ln_population_density"] is None
    assert rows[0]["lower95_per_mm4"] is None and rows[0]["upper95_per_mm4"] is None
    assert meta["fit"] is None
    assert rows[1]["lower95_per_mm4"] < rows[1]["population_density_per_mm4"] < rows[1]["upper95_per_mm4"]


def test_auto_edges_include_values_just_below_logarithmic_boundary():
    data = CSDInput((SizeRecord("min", 0.09999999999999999, 0.08), SizeRecord("max", 0.19, 0.15)),
                    3.0, "S", "test")
    rows, meta = calculate_csd(data, shape="sphere", bootstrap=0)
    assert sum(row["observed_count"] for row in rows) == 2
    assert meta["excluded_below"] == meta["excluded_above"] == 0


@pytest.mark.parametrize("edges", [[0, 2, 1], [-1, 0, 1], [0, 1], [0, 2, float("inf")], [4, 5, 6]])
def test_bad_or_empty_bin_ranges_raise(edges):
    with pytest.raises(ValueError):
        calculate_csd(specimen(), edges=edges)


def test_each_raster_and_table_entry_reaches_identical_csd(tmp_path):
    image = Image.new("L", (80, 60))
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 8, 13, 15), fill=255)
    draw.rectangle((28, 20, 39, 34), fill=255)
    draw.ellipse((52, 30, 69, 46), fill=255)
    path = tmp_path / "synthetic.png"
    image.save(path)
    outputs = run_csd_job(path, tmp_path / "image", kind="image", mm_per_pixel=0.1, whole_frame=True,
                          segmentation={"min_area_px": 2}, shape="sphere", bootstrap=0)
    mask = run_csd_job(path, tmp_path / "mask", kind="mask", mm_per_pixel=0.1, whole_frame=True,
                       shape="sphere", bootstrap=0)
    tables = run_csd_job(outputs["observed_grains"], tmp_path / "table", effective_area=48, area_unit="mm2",
                         shape="sphere", bootstrap=0)
    metadata = json.loads(outputs["metadata"].read_text(encoding="utf-8"))
    assert metadata["input"]["segmentation_dependent"]
    assert metadata["included_count"] == 3
    assert {"table", "curve", "metadata", "observed_grains", "segmentation_preview"} == set(outputs)
    with outputs["table"].open(encoding="utf-8-sig") as file:
        photo_rows = list(csv.DictReader(file))
    for other in (mask, tables):
        with other["table"].open(encoding="utf-8-sig") as file:
            equivalent = list(csv.DictReader(file))
        for first, second in zip(photo_rows, equivalent, strict=True):
            assert first["observed_count"] == second["observed_count"]
            assert float(first["population_density_per_mm4"]) == pytest.approx(float(second["population_density_per_mm4"]))


def test_main_cli_writes_paper_curve_and_provenance(tmp_path):
    source = tmp_path / "imagej.csv"
    source.write_text("Major,Minor\n0.2,0.14\n0.3,0.2\n0.45,0.3\n", encoding="utf-8")
    output = tmp_path / "analysis"
    assert main(["csd", str(source), "--output", str(output), "--unit", "mm", "--area", "3",
                 "--shape", "sphere"]) == 0
    assert all((output / name).is_file() for name in ("csd_curve.svg", "csd_table.csv", "csd_metadata.json"))
