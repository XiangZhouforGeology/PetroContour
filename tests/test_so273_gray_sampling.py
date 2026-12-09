import os
from pathlib import Path

import numpy as np
import pytest

from petrocontour.core import Polygon
from petrocontour.gray_sampling import open_gray, read_gray, recognize_grays
from petrocontour.project import photo_sha256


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
