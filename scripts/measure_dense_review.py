"""Reproduce the dense review test on Windows without a research photograph."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from .measure_large_images import _configure_desktop, _memory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Also remeasure every polygon without the cache")
    args = parser.parse_args()
    _configure_desktop()
    import numpy as np
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
    from petrocontour import __version__
    from petrocontour.core import Photo, analyze
    from petrocontour.project import Project
    from petrocontour.raster import accelerator
    from petrocontour.ui import MainWindow

    app = QApplication(["PetroContour", "-style", "Fusion"])
    window = MainWindow()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.resize(1380, 820)
    window.show()
    app.processEvents()
    tile = np.zeros((8, 8), dtype=np.uint8)
    tile[1:6, 1:6] = 255
    image = Image.fromarray(np.tile(tile, (320, 320))).convert("RGB")
    results = {"version": __version__, "native": accelerator is not None,
               "synthetic": True, "count": 102400, "timings_ms": {}}

    def fail(parent, title, reason, *args):
        raise RuntimeError(f"{title} {reason}")

    def step(name, action):
        start = perf_counter()
        action()
        app.processEvents()
        while window.update_timer.isActive():
            QTest.qWait(5)
        app.processEvents()
        assert not window.grab().isNull()
        results["timings_ms"][name] = round(1000*(perf_counter()-start), 2)

    # This is an isolated window with a synthetic frame and no saved project.
    QMessageBox.warning = QMessageBox.critical = fail
    with TemporaryDirectory(prefix="PetroContour-dense-") as folder:
        try:
            frame = Photo(image, Path(folder)/"synthetic.bmp", image.size, 1)
            window._activate(frame, Project(frame.path, image_size=image.size))
            step("segment", window._automatic)
            assert len(window.project.grains) == 102400
            assert window._measured.summary.target_area == 102400 * 21
            assert window._measured.summary.edge_count == 0
            window.locate_grain("G102400")
            assert window.selection == "G102400"
            step("confirm_last", window.confirm_selected)
            assert window.analysis.summary.complete_count == 1
            step("undo", window.undo)
            assert not window.analysis.summary.complete_count
            step("select_all", window.grain_table.selectAll)
            assert len(window._selected_review_ids()) == 102400
            step("confirm_all", window._batch_confirm_review_rows)
            assert window.analysis.summary.complete_count == 102400
            step("undo_batch", window.undo)
            assert window.analysis.summary.pending_count == 102400
            window._select(None)
            window._begin_area()
            step("review_area", lambda: window._accept_area(((0, 0), (320, 0), (320, 320), (0, 320))))
            assert len(window._review_scope_ids) == 1600
            step("confirm_and_advance", window._confirm_and_advance)
            assert window.analysis.summary.complete_count == 1
            step("leave_area", lambda: window._switch_area(None))
            step("mask", lambda: window.layer.setCurrentIndex(2))
            step("overlay", lambda: window.layer.setCurrentIndex(1))
            results.update(_memory())
            if args.verify:
                assert window.analysis == analyze(*image.size, window.project.grains)
                assert window._measured == analyze(*image.size, window.project.grains, include_pending=True)
                results["verified"] = True
            print(json.dumps(results, indent=2))
        finally:
            window.dirty = False
            window.close()


if __name__ == "__main__":
    main()
