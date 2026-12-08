import numpy as np

from petrocontour.core import _component_spans
from scripts.recover_pl29_figure import ink_mask, MIN_COMPONENT_AREA


def test_blue_ink_bridge_can_merge_grains_when_color_threshold_changes():
    rgb = np.full((7, 11, 3), 255, dtype=np.uint8)
    roi = np.ones(rgb.shape[:2], dtype=bool)
    rgb[2:4, 1:3] = rgb[2:4, 4:6] = (55, 125, 160)
    rgb[2, 3] = (90, 125, 140)
    rgb[1, 8] = (55, 125, 160)  # tiny isolated compression artifact
    rgb[4, 8] = (220, 160, 145)  # signed differences reject warm pixels
    rgb[5, 8] = (55, 125, 160)
    roi[5, 8] = False

    strict = _component_spans(ink_mask(rgb, roi, 55))
    loose = _component_spans(ink_mask(rgb, roi, 45))
    assert sorted(area for area, _ in strict) == [1, 4, 4]
    assert sorted(area for area, _ in loose) == [1, 9]
    assert sum(area >= MIN_COMPONENT_AREA for area, _ in strict) == 2
    assert sum(area >= MIN_COMPONENT_AREA for area, _ in loose) == 1
