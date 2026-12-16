import csv
import io
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

from PIL import Image
import pytest

from petrocontour.core import Calibration, Polygon, analyze, open_image
from petrocontour.project import Project, ProjectError, export_analysis, load_project, photo_sha256, save_project


@pytest.fixture
def research_project(tmp_path):
    image_path = tmp_path / "玄武岩原图.png"
    Image.new("RGB", (64, 40), "steelblue").save(image_path)
    project = Project(
        image_path, photo_sha256(image_path), (64, 40), (64, 40),
        specimen="PL-test", target="橄榄石", illumination="正交偏光（XPL）", notes="复核里程碑",
        roi=Polygon(((2, 2), (62, 2), (62, 38), (2, 38))),
        calibration=Calibration(0.2, 0.3, "mm"),
    )
    project.add_grain(Polygon(((4, 4), (12, 4), (12, 12), (4, 12))))
    project.add_grain(Polygon(((44, 4), (52, 4), (52, 12), (44, 12))), confirmed=False)
    return project


def test_project_roundtrip_uses_relative_source_and_preserves_data(tmp_path, research_project):
    path = tmp_path / "显微工作.pcproj"
    save_project(path, research_project)
    text = json.loads(path.read_text(encoding="utf-8"))
    assert text["image"]["path"] == "玄武岩原图.png"
    assert text["image"]["sha256"] == photo_sha256(research_project.image_path)
    assert load_project(path) == research_project


def test_large_project_json_preserves_fractional_points_and_shared_values(tmp_path, research_project):
    path = tmp_path / "复核.pcproj"
    research_project.notes = '交接记录\n"grains":[{}]，🪨'
    shape = Polygon(((4.125, 5), (12.99999999, 4), (12, 12), (4.125, 12)))
    for _ in range(500):
        research_project.add_grain(shape, confirmed=False, review_note='颗粒 "A"')
    save_project(path, research_project)
    record = json.loads(path.read_text(encoding="utf-8"))
    assert len(record["grains"]) == 502 and record["notes"] == research_project.notes
    assert load_project(path) == research_project
    # Also read external writers' whitespace, BOM and key order.
    path.write_text(json.dumps(record, sort_keys=True, indent=2), encoding="utf-8-sig")
    restored = load_project(path)
    assert restored == research_project
    assert restored.grains[-1].polygon.points[0][0] is restored.grains[-2].polygon.points[0][0]


def test_compact_array_and_standard_layouts_agree(tmp_path, research_project):
    path = tmp_path / "兼容工程.pcproj"
    research_project.notes = "a" * 65536
    save_project(path, research_project)
    text = path.read_text(encoding="utf-8")
    assert load_project(path) == research_project
    record = json.loads(text)
    record["extra"] = []
    path.write_text(json.dumps(record, separators=(",", ":")) + "\n", encoding="utf-8")
    assert load_project(path) == research_project
    research_project.segmentation = {"source": "test", "grains": [{"id": "metadata"}]}
    save_project(path, research_project)
    assert load_project(path) == research_project
    for bad in (text[:-3] + ",]}\n", text[:-3] + "]}junk\n", text.replace('},{"id":', '}{"id":')):
        assert text != bad
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ProjectError):
            load_project(path)


def test_interrupted_particle_encoding_preserves_previous_project(tmp_path, research_project, monkeypatch):
    from petrocontour import project

    path = tmp_path / "项目.pcproj"
    save_project(path, research_project)
    original = path.read_bytes()
    encode = project._grain_record

    def broken(grain):
        if grain.id == research_project.grains[-1].id:
            raise OSError("storage full")
        return encode(grain)

    monkeypatch.setattr(project, "_grain_record", broken)
    with pytest.raises(OSError, match="storage full"):
        save_project(path, research_project)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".petrocontour-*"))


def test_moving_project_and_source_together_relinks_path(tmp_path, research_project):
    original = tmp_path / "初始"
    original.mkdir()
    image = original / research_project.image_path.name
    shutil.copyfile(research_project.image_path, image)
    research_project.image_path = image
    project_file = original / "样品.pcproj"
    save_project(project_file, research_project)

    relocated = original.rename(tmp_path / "移动")
    loaded = load_project(relocated / project_file.name)
    assert loaded.image_path == relocated / image.name
    assert loaded.sha256 == photo_sha256(loaded.image_path)


@pytest.mark.parametrize(
    "update",
    [
        lambda p: p.update(schema_version=42),
        lambda p: p["image"].update(oriented_size=[-1, 40]),
        lambda p: p["image"].update(exif_orientation=99),
        lambda p: p["grains"].append(p["grains"][0]),
        lambda p: p.update(grains={}),
        lambda p: p["grains"][0].update(confirmed="yes"),
        lambda p: p["grains"][0].update(polygon=None),
        lambda p: p["calibration"].update(x_per_pixel=0),
        lambda p: p["calibration"].update(line=[[1, 2], [3, 4], [4, 4]]),
    ],
)
def test_project_rejects_bad_input(tmp_path, research_project, update):
    path = tmp_path / "project.pcproj"
    save_project(path, research_project)
    data = json.loads(path.read_text(encoding="utf-8"))
    update(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ProjectError):
        load_project(path)


def test_next_grain_stays_unique_after_old_schema_counter(tmp_path, research_project):
    path = tmp_path / "project.pcproj"
    save_project(path, research_project)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["next_id"] = 1
    path.write_text(json.dumps(data), encoding="utf-8")
    restored = load_project(path)
    assert restored.add_grain(restored.grains[0].polygon).id == "G0003"


def test_failed_save_keeps_previous_file_and_cleans_temp(tmp_path, research_project):
    path = tmp_path / "project.pcproj"
    save_project(path, research_project)
    previous = path.read_bytes()
    research_project.calibration_line = ((0, 0), (float("NaN"), 0))
    with pytest.raises(ValueError):
        save_project(path, research_project)
    assert path.read_bytes() == previous
    assert not list(tmp_path.glob(".petrocontour-*"))


def test_export_package_preserves_reproducibility_and_pending_status(tmp_path, research_project):
    image = open_image(research_project.image_path).image
    analysis = analyze(*image.size, research_project.grains, research_project.roi, research_project.calibration)
    export_path = tmp_path / "分析包.zip"
    export_analysis(export_path, research_project, image, analysis)
    with ZipFile(export_path) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {
            "颗粒测量.csv", "区域汇总.csv", "轮廓叠加.png", "轮廓叠加-无编号.png", "轮廓与分析元数据.json",
            "contours.svg", "contours-numbered.svg", "contours.png", "contours-numbered.png",
        }
        metadata = json.loads(archive.read("轮廓与分析元数据.json"))
        assert metadata["source_image"] == "玄武岩原图.png"
        assert metadata["source_sha256"] == research_project.sha256
        assert metadata["target"] == "橄榄石"
        assert metadata["calibration"]["y_per_pixel"] == 0.3
        assert metadata["grains"][1]["confirmed"] is False
        data = list(csv.DictReader(io.StringIO(archive.read("颗粒测量.csv").decode("utf-8-sig"))))
        assert [row["status"] for row in data] == ["complete", "pending"]
        overlay = Image.open(io.BytesIO(archive.read("轮廓叠加.png")))
        assert overlay.size == image.size
