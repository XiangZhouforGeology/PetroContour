import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from . import __version__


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
    parser.add_argument("--screenshot", metavar="PNG", type=Path, help="render the demo workspace to a PNG")
    parser.epilog = "Run PetroContour csd --help to calculate and export a crystal size distribution."
    args = parser.parse_args(argv)
    if args.smoke:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from .project import export_analysis, load_project, save_project
    from .ui import MainWindow

    app = QApplication([sys.argv[0]])
    app.setApplicationName("PetroContour")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("PetroContour")
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    if args.demo or args.smoke or args.screenshot:
        window.open_demo()
    if args.smoke:
        app.processEvents()
        if window.analysis is None or window.analysis.summary.complete_count != 4:
            return 2
        with TemporaryDirectory(prefix="petrocontour-smoke-") as directory:
            work = Path(directory)
            project_file = work / "岩相项目.pcproj"
            save_project(project_file, window.project)
            restored = load_project(project_file)
            if restored.grains != window.project.grains or restored.calibration != window.project.calibration:
                return 3
            results = work / "岩相分析.zip"
            export_analysis(results, restored, window.photo.image, window.analysis)
            with ZipFile(results) as archive:
                if archive.testzip() is not None or len(archive.namelist()) != 4:
                    return 4
        window.close()
        return 0
    if args.screenshot:
        def capture():
            window.canvas.fit_image()
            app.processEvents()
            app.exit(0 if window.grab().save(str(args.screenshot)) else 1)

        QTimer.singleShot(200, capture)
    return app.exec()
