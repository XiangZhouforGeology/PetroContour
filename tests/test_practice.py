"""Fixed checks against the NJU-094 photographs, not segmentation accuracy scores."""

import numpy as np
from PIL import Image
from PySide6.QtCore import QPointF

from petrocontour.practice import VIEWS, load_practice
from petrocontour.project import photo_sha256
from petrocontour.review_masks import grain_label_mask, review_roi_mask


def test_practice_scale_uses_tick_centres_and_excludes_caption():
    photo, project = load_practice()
    assert project.image_size == (1280, 1024)
    roi = review_roi_mask(*project.image_size, project.roi)
    assert roi[:957].all() and not roi[957:].any()

    # The row above the horizontal red bar cuts through two three-pixel ticks.
    strip = np.asarray(photo.image.convert("RGB"))[999, 1116:1240]
    red = np.flatnonzero((strip[:, 0] > 150) & (strip[:, 1] < 120)) + 1116
    assert red.tolist() == [1122, 1123, 1124, 1232, 1233, 1234]
    centres = red.reshape(2, 3).mean(axis=1) + 0.5
    assert project.calibration_line == tuple((x, 1004.5) for x in centres)
    scale = project.calibration
    assert scale.x_per_pixel == scale.y_per_pixel == 200 / 110 and scale.unit == "µm"


def test_practice_keeps_tips_and_cracks_but_excludes_neighbours():
    _, project = load_practice()
    labels, ids = grain_label_mask(*project.image_size, project.grains, project.roi)
    assert ids == ((1, "G0001"), (2, "G0002"), (3, "G0003"), (4, "G0004"))
    assert np.bincount(labels.ravel())[1:].tolist() == [139189, 1967, 5388, 3771]
    assert not labels[957:].any()
    # Large crystal tips, internal fractures, two left-hand grains, lower right.
    anchors = {
        1: [(862, 351), (420, 899), (532, 905), (838, 465), (738, 610), (698, 710)],
        2: [(197, 390), (213, 412)],
        3: [(63, 603), (92, 624), (123, 665)],
        4: [(1027, 906), (1052, 922)],
        0: [(570, 395), (515, 650), (817, 650), (200, 441), (60, 568),
            (112, 590), (76, 677), (956, 364), (1030, 855)],
    }
    for label, points in anchors.items():
        for x, y in points:
            assert labels[y, x] == label, (x, y)


def test_registration_maps_same_cracks_and_bright_tips_in_both_references():
    for i, (_, path, digest, transform) in enumerate(VIEWS):
        assert photo_sha256(path) == digest and transform.isInvertible()
        if i == 0:
            assert transform.isIdentity()
            continue
        with Image.open(path) as photo:
            gray = np.asarray(photo.convert("L"))

        def sample(x, y):
            point = transform.map(QPointF(x + 0.5, y + 0.5))
            a, b = int(point.x()), int(point.y())
            return gray[b-2:b+3, a-2:a+3].mean()

        assert max(sample(838, 465), sample(738, 610), sample(698, 710)) < 65
        assert min(sample(862, 351), sample(420, 899), sample(532, 905)) > 95
        if i == 2:
            assert min(sample(862, 351), sample(420, 899), sample(532, 905)) > 145
            assert max(sample(570, 395), sample(515, 650), sample(817, 650)) < 60
