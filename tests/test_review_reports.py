import codecs
import csv
from io import BytesIO, StringIO
from types import SimpleNamespace
from zipfile import ZipFile

from PIL import Image
import pytest

from petrocontour.core import Measurement, Polygon
from petrocontour.review_reports import write_contact_sheet, write_review_queue


def _review(grain_id, *, confirmed=False, flagged=False, note="", outside=False):
    x = 90 if outside else 6
    return SimpleNamespace(
        id=grain_id, confirmed=confirmed, review_flagged=flagged, review_note=note,
        polygon=Polygon(((x, 7), (x + 10, 7), (x + 10, 19), (x, 19))),
    )


def test_queue_csv_preserves_measurement_order_units_and_notes(tmp_path):
    path = tmp_path / "颗粒复核.csv"
    grains = [_review("标样-3", confirmed=True), _review("=1+2", flagged=True, note="接触,待核\n=1")]
    measurements = [Measurement("标样-3", "complete", area=0.25, equivalent_diameter=0.56)]
    write_review_queue(path, grains, measurements, "mm")
    assert path.read_bytes().startswith(codecs.BOM_UTF8)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        accepted, pending = list(csv.DictReader(stream))
    assert (accepted["grain_id"], accepted["status"], accepted["area"], accepted["length_unit"]) == (
        "标样-3", "complete", "0.25", "mm",
    )
    assert (pending["grain_id"], pending["status"], pending["flagged"], pending["review_note"], pending["area"]) == (
        "'=1+2", "pending", "True", "接触,待核\n=1", "",
    )


def test_contact_sheet_streams_full_and_short_pages_and_keeps_full_ids(tmp_path):
    path = tmp_path / "复核缩略图.zip"
    image = Image.new("L", (40, 45), 95)
    first = _review("完整编号-" * 25, flagged=True)
    others = (_review(f"G{index}", outside=(index == 20)) for index in range(1, 21))
    assert write_contact_sheet(path, image, (grain for grain in [first, *others])) == 2
    with ZipFile(path) as bundle:
        assert bundle.namelist() == ["page-0001.png", "page-0002.png", "index.csv"]
        with Image.open(BytesIO(bundle.read("page-0001.png"))) as page:
            assert page.size == (912, 950)
            assert (255, 210, 103) in set(page.getdata())
        with Image.open(BytesIO(bundle.read("page-0002.png"))) as page:
            assert page.size == (912, 190)
        index = bundle.read("index.csv")
    assert index.startswith(codecs.BOM_UTF8)
    rows = list(csv.DictReader(StringIO(index.decode("utf-8-sig"))))
    assert len(rows) == 21
    assert rows[0]["grain_id"] == first.id
    assert rows[0]["flagged"] == "True"
    assert (rows[-1]["page"], rows[-1]["tile"], rows[-1]["crop_available"]) == ("page-0002.png", "1", "False")


def test_contact_sheet_render_failure_preserves_existing_archive(tmp_path, monkeypatch):
    path = tmp_path / "existing.zip"
    path.write_bytes(b"old export")
    image = Image.new("RGB", (30, 30))
    original_save = Image.Image.save
    writes = 0

    def save(sheet, *args, **kwargs):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise OSError("simulated page write failure")
        return original_save(sheet, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", save)
    with pytest.raises(OSError, match="simulated"):
        write_contact_sheet(path, image, [_review(f"G{index}") for index in range(21)])
    assert path.read_bytes() == b"old export"
    assert list(tmp_path.iterdir()) == [path]
    with pytest.raises(ValueError, match="没有可导出"):
        write_contact_sheet(path, image, [])


def test_queue_csv_failure_keeps_existing_file(tmp_path):
    path = tmp_path / "queue.csv"
    path.write_bytes(b"original")

    def interrupted():
        yield _review("G0001")
        raise OSError("simulated source failure")

    with pytest.raises(OSError, match="simulated"):
        write_review_queue(path, interrupted(), [], "px")
    assert path.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [path]
