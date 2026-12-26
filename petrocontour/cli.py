import argparse
import os
from pathlib import Path
import sys

from . import __version__


def _configure_desktop():
    # The desktop worker measures small arrays and 2x2 matrices. A BLAS pool
    # per logical CPU commits hundreds of MiB on Windows for no useful gain.
    # Keep any explicit user choice. Do not change library or CLI callers.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["csd"]:
        from .csd_workflow import main as csd_main

        return csd_main(argv[1:])
    parser = argparse.ArgumentParser(prog="PetroContour")
    parser.add_argument("--version", action="version", version=f"PetroContour {__version__}")
    parser.add_argument("--demo", action="store_true", help="open the included basalt teaching image")
    parser.add_argument("--smoke", action="store_true", help="validate the packaged desktop workflow")
    parser.add_argument("--check-install", action="store_true", help="check the desktop and bundled resources without showing a window")
    parser.add_argument("--screenshot", metavar="PNG", type=Path, help="render the demo workspace to a PNG")
    parser.epilog = "Run PetroContour csd --help to calculate and export a crystal size distribution."
    args = parser.parse_args(argv)
    _configure_desktop()
    if args.smoke:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtWidgets import QApplication

    from .ui import MainWindow

    app = QApplication([sys.argv[0], "-style", "Fusion"])
    app.setApplicationName("PetroContour")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("PetroContour")
    # On Windows the animated placeholder receives the first click before
    # the real list is visible. Keep popups immediate within PetroContour.
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
    window = MainWindow()
    if args.check_install:
        # Exercise the native platform and the actual welcome screen once during
        # setup. No project, event loop, tray icon or resident helper is needed.
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        app.processEvents()
        ready = (not window.windowIcon().pixmap(32, 32).isNull()
                 and not window.welcome_preview.pixmap().isNull()
                 and window.target.isEnabled() and window.illumination.isEnabled()
                 and window.project is None)
        window.close()
        return 0 if ready else 25
    window.show()
    if args.smoke:
        from PySide6.QtTest import QTest
        if getattr(sys, "frozen", False):
            from .raster import accelerator
            if accelerator is None:
                return 28

        for field, name in ((window.target, "斜长石"), (window.illumination, "单偏光（PPL）")):
            row = field.findText(name)
            if not field.isEnabled() or row < 0:
                return 22
            field.showPopup()
            view = field.view()
            point = view.visualRect(view.model().index(row, 0)).center()
            if not view.isVisible() or not view.viewport().rect().contains(point):
                return 23
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            if view.isVisible() or field.currentText() != name or window.project is not None or window.dirty:
                return 24
    if args.demo or args.smoke or args.screenshot:
        window.open_demo()
    if args.smoke:
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from PIL import Image

        from .core import Polygon, open_image
        from .gray_dialog import GraySamplingDialog
        from .gray_sampling import read_gray, recognize_grays
        from .project import Project, export_analysis, load_project, save_project
        from .review_geometry import pixel_area

        app.processEvents()
        if window.analysis is None or window.analysis.summary.complete_count != 4:
            return 2
        from .practice import PracticeComparison

        window.compare_btn.click()
        comparison = app.activeModalWidget()
        if not isinstance(comparison, PracticeComparison) or len(comparison.panes) != 3:
            return 25
        comparison.toggle.click()
        if any(pane.show_outline or pane.grab().isNull() for pane in comparison.panes):
            return 25
        comparison.reject()
        with TemporaryDirectory(prefix="petrocontour-smoke-") as directory:
            work = Path(directory)
            # The installer must include the Excel reader, template and Qt SVG renderer.
            from .table_input import read_tables
            tables = window.open_tables()
            tables.example()
            if (not tables.report or tables.report.total.count != 240 or tables.report.area_mm2 != 4
                    or len(tables.report.field_curves) != 2 or tables.output_view.grab().isNull()):
                return 28
            tables.save_to(work / "测量表结果")
            if (not tables.output_path or not (tables.output_path / "粒度频率分布.png").is_file()
                    or len(read_tables(tables.output_path / "csd_by_field.csv")) != 2):
                return 29
            tables.close()
            project_file = work / "岩相项目.pcproj"
            save_project(project_file, window.project)
            restored = load_project(project_file)
            if restored.grains != window.project.grains or restored.calibration != window.project.calibration:
                return 3
            results = work / "岩相分析.zip"
            export_analysis(results, restored, window.photo.image, window.analysis)
            with ZipFile(results) as archive:
                if archive.testzip() is not None or not {"contours.svg", "contours-numbered.png",
                                                         "轮廓叠加.png"} <= set(archive.namelist()):
                    return 4
            fixture = work / "灰度采样.tif"
            gray = Image.new("I;16", (8, 4), 1024)
            gray.paste(Image.new("I;16", (4, 4), 2048), (4, 0))
            gray.save(fixture)
            dialog = GraySamplingDialog(open_image(fixture), parent=window)
            values = [read_gray(dialog.pixels, x, 1) for x in (1, 5)]
            match = recognize_grays(dialog.pixels, values, 0)
            dialog.close()
            if values != [1024, 2048] or match.class_counts != (16, 16):
                return 5
            reviewed = Project(fixture)
            window._activate(open_image(fixture), reviewed)
            grain = reviewed.add_grain(Polygon(((1, 1), (7, 1), (7, 3), (1, 3))))
            window._select(grain.id)
            window._start_review_cut()
            window._apply_review_cut(((4, 0), (4, 4)))
            if len(reviewed.grains) != 2 or any(g.confirmed for g in reviewed.grains):
                return 6
            window._apply_review_merge(*reviewed.grains)
            if len(reviewed.grains) != 1 or pixel_area(reviewed.grains[0].polygon, 8, 4) != 12:
                return 7
            from .analysis_session import compute_results
            from .core import Calibration
            from .project_output import save_results
            from .result_view import ResultDialog
            from .segmentation import apply_segmentation, segment_photo

            source = work / "原图.png"
            original = Image.new("L", (80, 60))
            original.paste(220, (12, 9, 28, 30))
            original.paste(220, (42, 18, 64, 43))
            original.save(source)
            photo = open_image(source)
            auto = apply_segmentation(Project(source, calibration=Calibration(1, 1, "µm")),
                                      *segment_photo(photo.image, None))
            window._activate(photo, auto)
            analysis = compute_results(auto, photo.image.size)
            viewer = ResultDialog(window, analysis)
            if viewer.particles.model().rowCount() != 2 or analysis.metadata.get("included_count") != 2:
                return 8
            viewer.close()
            window.grain_table.selectRow(1)
            position = window.canvas.view_position()
            if not position or position.zoom <= 1 or window.selection != auto.grains[1].id:
                return 21
            folder = save_results(analysis, photo.image)
            saved = load_project(folder / "project.pcproj")
            if saved != auto:
                return 9
            if not (folder / "csd_curve.svg").is_file():
                return 10
            from .vector_input import read_vectors
            from .rule_split import rectangular_split

            imported = read_vectors((folder / "contours.svg").read_bytes())
            if ([p for _, p in imported.items] != [g.polygon for g in auto.grains]
                    or not (folder / "contours-numbered.png").is_file()):
                return 26
            if len(rectangular_split(Polygon(((2, 2), (32, 2), (32, 32), (2, 32))), 80, 60)) != 3:
                return 27
            if compute_results(saved, photo.image.size).rows != analysis.rows:
                return 11
            window.dirty = False
            from .guides import GuideDialog
            from PySide6.QtGui import QPixmap
            from PySide6.QtWidgets import QAbstractButton, QDoubleSpinBox, QMenuBar
            from .controls import FieldHelp

            if not window.windowFlags() & Qt.WindowType.FramelessWindowHint or window.findChildren(QMenuBar):
                return 12
            if not window._open_photo(fixture) or window.project_path != fixture.resolve().with_suffix(".pcproj"):
                return 13
            window.target.setCurrentText("单斜辉石")
            if not window.save_current() or not window._open_photo(fixture) or window.project.target != "单斜辉石":
                return 14
            guide = GuideDialog(window, "review")
            guide.switches.button(0).click()
            if guide.diagram.topic != "review" or guide.diagram.after or guide.grab().isNull():
                return 15
            guide.close()
            if window.findChild(QAbstractButton, "info_target") or window.findChild(QAbstractButton, "info_illumination"):
                return 20
            window.target.showPopup()
            view = window.target.view()
            rect = view.visualRect(view.model().index(window.target.findText("单斜辉石"), 0))
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(rect.right() - 16, rect.center().y()))
            app.processEvents()
            help_dialog = app.activeModalWidget()
            if (not isinstance(help_dialog, FieldHelp) or help_dialog.browser.currentText() != "单斜辉石"
                    or help_dialog.browser.count() < 33):
                return 20
            help_dialog.reject()
            window.target.lineEdit().clear_button.click()
            if window.project.target or len(window.theme_button.items) < 4:
                return 16
            window.layer.group.button(2).click()
            if window.canvas._layer != "mask":
                return 17

            def input_spacing():
                dialog = app.activeModalWidget()
                if dialog:
                    field = dialog.findChild(QDoubleSpinBox)
                    if field:
                        field.setValue(0.5)
                    dialog.accept()

            QTimer.singleShot(0, input_spacing)
            window.spacing_btn.click()
            if window.project.calibration != Calibration(0.5, 0.5, "µm"):
                return 18
            for asset in ("chevron.svg", "up.svg", "checked.svg"):
                if QPixmap(str(Path(__file__).with_name("assets") / asset)).isNull():
                    return 19
            # Exercise the actual packaged pipeline past the old 20,000 cap,
            # including the lazy measurement module and an incremental edit.
            import numpy as np
            tile = np.zeros((8, 8), dtype=np.uint8)
            tile[1:6, 1:6] = 255
            dense = work / "dense.png"
            Image.fromarray(np.tile(tile, (142, 142))).save(dense)
            frame = open_image(dense)
            window._activate(frame, Project(dense, image_size=frame.image.size))
            if not window._automatic() or len(window.project.grains) != 142**2:
                return 31
            if window._measured.summary.target_area != 21*142**2:
                return 32
            window.locate_grain("G20164")
            window.confirm_selected()
            if window.analysis.summary.complete_count != 1 or window.canvas.grab().isNull():
                return 33
            window.undo()
            if window.analysis.summary.pending_count != 142**2:
                return 34
            window.dirty = False
        window.close()
        return 0
    if args.screenshot:
        def capture():
            window.canvas.fit_image()
            app.processEvents()
            app.exit(0 if window.grab().save(str(args.screenshot)) else 1)

        QTimer.singleShot(200, capture)
    return app.exec()
