"""Time the Windows desktop on disposable copies of P02 and PL29.

Run from the repository with python -m scripts.measure_large_images. For a
separate repeated-segmentation process supply --mode repeat --rounds 4.
"""

import argparse
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
import weakref

from petrocontour.cli import _configure_desktop


class _Memory(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in
        ("peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "commit", "peak_commit", "private")
    ]


def _memory():
    data = _Memory()
    data.cb = ctypes.sizeof(data)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(data), data.cb):
        raise ctypes.WinError()
    return {f"{key}_mib": round(getattr(data, key) / 1048576, 2)
            for key in ("ws", "peak_ws", "private", "peak_commit")}


def _exercise(sources, mode, rounds, log, *, render=False, edits=0, advance=0):
    _configure_desktop()
    from PySide6.QtCore import QEvent, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
    from petrocontour.ui import MainWindow

    app = QApplication(["PetroContour", "-style", "Fusion"])
    app.setOrganizationName("PetroContour")
    app.setApplicationName("PetroContour")
    w = MainWindow()
    if render:
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(1340, 825)
    ticks = []
    timer = QTimer()
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(lambda: ticks.append(perf_counter()))
    timer.start(16)

    def fail(parent, title, reason, *args):
        raise RuntimeError(f"{title} {reason}")

    # Only the isolated benchmark window, never a live user project.
    QMessageBox.warning = QMessageBox.critical = fail
    QMessageBox.question = lambda *args: QMessageBox.StandardButton.Yes

    def drain():
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    def record(stage, **extra):
        print(json.dumps(dict(img=name, run=n, stage=stage, **extra, **_memory())), file=log, flush=True)

    def step(stage, action, *, wait=False):
        ticks.clear()
        start = perf_counter()
        result = action()
        drain()
        if wait:
            while w.update_timer.isActive():
                QTest.qWait(5)
            drain()
        before_paint = perf_counter()
        if render:
            assert not w.grab().isNull()
        end = perf_counter()
        times = [start, *ticks, end]
        record(stage, ms=round(1000 * (end - start), 2), capture_ms=round(1000 * (end-before_paint), 2),
               gap=round(1000 * max(b - a for a, b in zip(times, times[1:])), 2))
        return result

    def review(index, shift):
        grain = w.project.grains[index]
        step("select", lambda: w._select(grain.id))
        step("focus", w.review_focus_selected)
        step("confirm", w.confirm_selected, wait=True)
        assert w.project.grains[index].confirmed
        points = list(grain.polygon.points)
        if shift:
            points = [(x + 1, y) for x, y in points]
        else:
            x, y = points[0]
            points[0] = x + 0.1, y + 0.1
        before = w._measured
        step("edit", lambda: w._edit_polygon(grain.id, points), wait=True)
        assert not w.project.grains[index].confirmed and w.project.grains[index].polygon != grain.polygon
        if shift:
            dx = w._measured.measurements[index].centroid_x_px - before.measurements[index].centroid_x_px
            assert abs(dx - 1) < 1e-8
        step("undo", w.undo, wait=True)
        assert w.project.grains[index].confirmed and w._measured == before
        if not shift:
            step("undo", w.undo, wait=True)
            assert w.project.grains[index] == grain

    def stress(count):
        """Accumulate real edits and confirmations before an independent pixel replay."""
        from petrocontour.core import analyze

        items = [g for g in w.project.grains if not g.polygon.holes and
                 all(0 < x < w.photo.width-1 and 0 < y < w.photo.height-1 for x, y in g.polygon.points)]
        assert count <= len(items)
        for i in range(count):
            grain = items[i*len(items)//count]
            step("pick", lambda: w._select(grain.id))
            step("locate", w.review_focus_selected)
            pos = w._review_positions[grain.id]
            old = w._measured.measurements[pos]
            moved = [(x+1, y) for x, y in grain.polygon.points]
            step("change", lambda: w._edit_polygon(grain.id, moved), wait=True)
            assert abs(w._measured.measurements[pos].centroid_x_px-old.centroid_x_px-1) < 1e-8
            step("approve", w.confirm_selected, wait=True)
            assert w.project.grains[pos].confirmed and w.analysis.summary.pending_count == len(w.project.grains)-1-i
        step("undo", w.undo, wait=True)
        step("redo", w.redo, wait=True)
        assert w.analysis == analyze(*w.photo.image.size, w.project.grains)
        assert w._measured == analyze(*w.photo.image.size, w.project.grains, include_pending=True)
        record("replayed", edits=count)

    def priority_queue(count):
        """Walk the largest remaining candidates while the table shrinks."""
        from petrocontour.core import analyze

        w.review_status.setCurrentIndex(w.review_status.findData("pending"))
        w.review_order.setCurrentIndex(next(i for i in range(w.review_order.count())
                                             if w.review_order.itemData(i) == ("area", True)))
        assert w.review_order.currentData() == ("area", True)
        initial = w._review_pending_ids.copy()
        assert 0 < count < len(initial)
        w._select(initial[0])
        for i in range(count):
            step("advance", w._confirm_and_advance, wait=True)
            assert w.selection == initial[i+1] == w._review_pending_ids[0]
        assert w._review_pending_ids == initial[count:]
        assert all(w._review_rows_by_id[k] == i for i, k in enumerate(initial[count:]))
        assert w.analysis == analyze(*w.photo.image.size, w.project.grains)
        record("advanced", confirmations=count)

    def cycle():
        step("segment", w._automatic)
        assert w._last_result is not None
        # Undo replaces the project's list. Keep an immutable pre-edit
        # snapshot alongside the corresponding measurements for the digest.
        grains = tuple(w.project.grains)
        initial = w._measured
        assert (len(grains), w._measured.summary.target_area) == {
            "P02": (3171, 842013), "PL29": (66395, 5336246),
        }[name]
        refs = [weakref.ref(x) for x in (w.photo, w.project, grains[0], w._last_result)]
        repeat = mode == "repeat"
        for _ in range(1 if repeat else 2):
            for _ in range(18 if repeat else 9):
                step("zoom", w.canvas.zoom_in)
            for _ in range(6 if repeat else 3):
                step("zoom", w.canvas.zoom_out)
            step("settle", lambda: QTest.qWait(175))
            if repeat:
                for i in range(8):
                    center = w.photo.width / 2 + i * 20, w.photo.height / 2 + i * 20
                    step("pan", lambda: w.canvas.center_on(center))
            step("fit", w.canvas.fit_image)
        review(len(grains) // 2, repeat)
        if not repeat:
            review(len(grains) // 3, False)
            assert tuple(w.project.grains) == grains and w._measured == initial
        step("reset", w.canvas.fit_image)
        if n == 1:
            digest = sha256()
            for grain in grains:
                digest.update(repr(grain).encode())
            assert digest.hexdigest() == {
                "P02": "3d0416bb8fc071674ac5d6191422f11a96b75a501d3489f7f075b2e3174dc52a",
                "PL29": "b2ff28b01055fd7178a4b2f706de9191ab892d1ce35203f9b20678f49b3074d8",
            }[name]
            measurements = sha256(repr(initial.measurements).encode()).hexdigest()
            assert measurements == {
                "P02": "66bd2deb84ef1f914e1fce3465d3b96401a290cb5847611c5e927601154264f8",
                "PL29": "5189c9938944752faee3425d8c87e8f088d88c60d2334b6090e8a3ad73ebd90a",
            }[name]
            record("digest", contours=digest.hexdigest(), measurements=measurements)
        if edits:
            stress(edits)
        if advance:
            priority_queue(advance)
        record("reviewed", widgets=len(app.allWidgets()), grains=len(grains))
        return refs

    w.show()
    drain()
    refs = []
    cases = [(n, name) for n in range(1, rounds + 1) for name in sources]
    if mode == "repeat":
        cases.sort(key=lambda case: case[1])
    try:
        for n, name in cases:
            if mode != "repeat" or n == 1:
                w.dirty = False
                if not step("open", lambda: w._open_photo(sources[name])):
                    raise RuntimeError("Could not open fixture")
                assert not w.project.grains and all(ref() is None for ref in refs)
                for _ in range(3):
                    step("raw_zoom", w.canvas.zoom_in)
                step("fit", w.canvas.fit_image)
            refs = cycle()
        w.dirty = False
        if not step("reopen", lambda: w._open_photo(sources["P02"])):
            raise RuntimeError("Could not reopen P02")
        assert all(ref() is None for ref in refs)
        record("final", widgets=len(app.allWidgets()))
    finally:
        timer.stop()
        w.dirty = False
        w.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--p02", default=os.environ.get("PETROCONTOUR_P02_TIFF"), type=Path)
    parser.add_argument("--pl29", default=os.environ.get("PETROCONTOUR_PL29_PHOTO"), type=Path)
    parser.add_argument("--mode", choices=("alternate", "repeat"), default="alternate")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--render", action="store_true", help="Hidden desktop, force one full-window repaint per step")
    parser.add_argument("--edits", type=int, default=0, help="Accumulate edits per photo and verify with full replay")
    parser.add_argument("--advance", type=int, default=0, help="Confirm in descending area order, pending only")
    args = parser.parse_args()
    if os.name != "nt" or not args.p02 or not args.pl29 or args.rounds < 1 or min(args.edits, args.advance) < 0:
        parser.error("Provide both original image paths and a positive round count on Windows")
    with TemporaryDirectory(prefix="PetroContour-") as scratch, args.report.open("x", encoding="utf-8") as log:
        sources = {name: copyfile(path, Path(scratch) / (name + path.suffix))
                   for name, path in (("P02", args.p02), ("PL29", args.pl29))}
        _exercise(sources, args.mode, args.rounds, log, render=args.render, edits=args.edits, advance=args.advance)


if __name__ == "__main__":
    main()
