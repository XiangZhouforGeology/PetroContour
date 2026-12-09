import codecs
import csv
from io import BytesIO, StringIO
import json
from zipfile import ZipFile

import numpy as np
from PIL import Image
import pytest

from petrocontour.core import Calibration, Grain, Polygon, analyze
from petrocontour.csd_inputs import from_analysis, load_mask
from petrocontour.review_masks import (
    grain_label_mask, review_roi_mask, write_review_label_bundle, write_review_roi_mask,
)


def _ring(left, top, right, bottom):
    return (left, top), (right, top), (right, bottom), (left, bottom)


def test_label_bundle_roundtrips_anisotropic_scale_and_region_with_hole(tmp_path):
    roi = Polygon(_ring(2, 1, 16, 13), [_ring(9, 4, 11, 6)])
    grains = [
        Grain("已确认-1", Polygon(_ring(4, 3, 7, 8), [_ring(5, 4, 6, 5)])),
        Grain("edge", Polygon(_ring(0, 8, 4, 11))),
        Grain("pending", Polygon(_ring(4, 3, 7, 8)), confirmed=False),
        Grain("out", Polygon(_ring(17, 3, 19, 7))),
    ]
    calibration = Calibration(20, 40, "µm")
    expected = from_analysis(analyze(20, 14, grains, roi, calibration))
    valid = review_roi_mask(20, 14, roi)
    labels, index = grain_label_mask(20, 14, grains, roi)
    assert labels.dtype == np.uint16
    assert index == ((1, "已确认-1"), (2, "edge"))
    assert labels[4, 5] == 0
    assert labels[9, 0] == 2

    target = tmp_path / "带标尺粒子标签.zip"
    write_review_label_bundle(target, labels, index, roi_mask=valid, calibration=calibration)
    with ZipFile(target) as bundle:
        index_content = bundle.read("label-index.csv")
        assert index_content.startswith(codecs.BOM_UTF8)
        assert list(csv.reader(StringIO(index_content.decode("utf-8-sig")))) == [
            ["label", "grain_id"], ["1", "已确认-1"], ["2", "edge"],
        ]
        metadata = json.loads(bundle.read("mask-metadata.json"))
        assert metadata["image_size"] == [20, 14]
        assert metadata["roi_pixels"] == int(valid.sum())
        roi_path = tmp_path / metadata["roi_mask"]
        labels_path = tmp_path / metadata["label_image"]
        roi_path.write_bytes(bundle.read(metadata["roi_mask"]))
        labels_path.write_bytes(bundle.read(metadata["label_image"]))
    actual = load_mask(labels_path, labelled=True, roi_path=roi_path, calibration=Calibration(**metadata["calibration"]))
    assert actual.effective_area_mm2 == pytest.approx(expected.effective_area_mm2)
    assert actual.pixel_size_mm == expected.pixel_size_mm
    assert len(actual.grains) == len(expected.grains) == 1
    assert (actual.grains[0].major_mm, actual.grains[0].minor_mm, actual.grains[0].area_mm2) == pytest.approx(
        (expected.grains[0].major_mm, expected.grains[0].minor_mm, expected.grains[0].area_mm2),
    )
    assert "Excluded 1 edge grain(s)." in actual.warnings


def test_keeps_unclipped_pixels_of_disconnected_raster_so_csd_excludes_edge(tmp_path):
    roi = Polygon(_ring(0, 0, 10, 10))
    # The narrow bridge lies between pixel centers. The measured shape has two raster islands.
    ring = ((2, 2), (6, 2), (6, 3.02), (12, 3.02), (12, 2), (16, 2), (16, 6),
            (12, 6), (12, 3.04), (6, 3.04), (6, 6), (2, 6))
    grains = [Grain("bridge", Polygon(ring)), Grain("complete", Polygon(_ring(7, 6, 9, 8)))]
    calibration = Calibration(0.01, 0.01)
    assert [item.status for item in analyze(20, 14, grains, roi, calibration).measurements] == ["edge", "complete"]
    labels, index = grain_label_mask(20, 14, grains, roi)
    write_review_label_bundle(tmp_path / "data.zip", labels, index)
    with ZipFile(tmp_path / "data.zip") as bundle:
        (tmp_path / "grain-labels.png").write_bytes(bundle.read("grain-labels.png"))
    write_review_roi_mask(tmp_path / "roi.png", review_roi_mask(20, 14, roi))
    result = load_mask(tmp_path / "grain-labels.png", roi_path=tmp_path / "roi.png", labelled=True, calibration=calibration)
    assert [item.grain_id for item in result.grains] == ["2"]
    assert "Excluded 1 edge grain(s)." in result.warnings


def test_labels_reject_confirmed_overlap_but_ignore_pending(tmp_path):
    shape = Polygon(_ring(3, 3, 7, 7))
    grains = [Grain("G0044", shape), Grain("G0047", shape, confirmed=False)]
    labels, index = grain_label_mask(10, 10, grains, None)
    assert index == ((1, "G0044"),)
    assert int(np.count_nonzero(labels)) == 16
    with pytest.raises(ValueError, match="G0047 与 G0044"):
        grain_label_mask(10, 10, [grains[0], Grain("G0047", shape)], None)
    with pytest.raises(ValueError, match="编号 G0044 重复"):
        grain_label_mask(10, 10, [grains[0], grains[0]], None)
    with pytest.raises(ValueError, match="没有已确认"):
        grain_label_mask(10, 10, [grains[1]], None)
    with pytest.raises(ValueError, match="尺寸必须一致"):
        write_review_label_bundle(tmp_path / "labels.zip", labels, index, roi_mask=np.ones((9, 9), dtype=np.bool_))
    with pytest.raises(ValueError, match="单一前景值"):
        write_review_roi_mask(tmp_path / "roi.png", np.array([[-1, -1]], dtype=np.int8))
    assert not list(tmp_path.iterdir())


def test_preserves_instance_values_above_8_bits(tmp_path):
    labels = np.array([[0, 300], [65535, 0]], dtype=np.uint16)
    output = tmp_path / "labels.zip"
    write_review_label_bundle(output, labels, [(300, "A"), (65535, "B")])
    with ZipFile(output) as archive, Image.open(BytesIO(archive.read("grain-labels.png"))) as decoded:
        assert np.array_equal(np.asarray(decoded), labels)
