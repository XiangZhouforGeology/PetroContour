import os
from pathlib import Path

import numpy as np
import pytest

from petrocontour.core import Polygon
from petrocontour.gray_sampling import open_gray, read_gray, recognize_grays
from petrocontour.project import photo_sha256
from petrocontour.analysis_session import compute_results
from petrocontour.core import Calibration
from petrocontour.project import Project, ResultOptions
from petrocontour.segmentation import apply_segmentation, segment_samples


def test_so273_sampled_grays_exclude_microscope_footer():
    path = os.environ.get("PETROCONTOUR_SO273_TIFF")
    if not path:
        pytest.skip("Set PETROCONTOUR_SO273_TIFF to the private SO273 SEM fixture.")
    source = Path(path)
    assert photo_sha256(source) == "c2503fd9aa2b2406d455e09a554263ae0c84c57473df76af36cdac87730c04dc"
    gray = open_gray(source)
    assert gray.shape == (1536, 2048)
    selected = [read_gray(gray, x + 0.5, y + 0.5) for x, y in [(233, 228), (1737, 700), (797, 895)]]
    assert selected == [62, 82, 134]
    boundary = 1393
    roi = Polygon(((0, 0), (2048, 0), (2048, boundary), (0, boundary)))
    result = recognize_grays(gray, selected, 6, roi=roi)
    assert result.roi_pixels == 2_852_864
    assert result.class_counts == (776_300, 440_155, 214_181)
    assert not result.mask[boundary:].any()
    for index, value in enumerate(selected, 1):
        expected = np.abs(gray[:boundary].astype(np.int16) - value) <= 6
        assert np.array_equal(result.class_map[:boundary] == index, expected)


def test_so273_editable_gray_categories_share_area_but_change_csd_population():
    path = os.environ.get("PETROCONTOUR_SO273_TIFF")
    if not path:
        pytest.skip("Set PETROCONTOUR_SO273_TIFF to the private SO273 SEM fixture.")
    roi = Polygon(((0, 0), (2048, 0), (2048, 1393), (0, 1393)))
    project = Project(Path(path), roi=roi, calibration=Calibration(100/108, 100/108, "µm"))
    points = [(233, 228), (1737, 700), (797, 895)]
    result = recognize_grays(open_gray(path), [62, 82, 134], 6, roi=roi, min_area_px=50)
    project = apply_segmentation(project, *segment_samples(result, points, 50))
    full = compute_results(project, (2048, 1536))
    assert full.metadata["categories"] == {"灰度 62": 352, "灰度 82": 157, "灰度 134": 518}
    assert full.metadata["included_count"] == 955 and full.analysis.summary.edge_count == 72
    project.options = ResultOptions(("灰度 82",))
    chosen = compute_results(project, (2048, 1536))
    assert chosen.metadata["included_count"] == 155 and chosen.analysis.summary.edge_count == 2
    assert chosen.analysis.summary.roi_area == full.analysis.summary.roi_area
    assert chosen.analysis.summary.area_fraction == pytest.approx(0.10767740768575018)
