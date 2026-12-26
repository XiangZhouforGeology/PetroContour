"""Qt flows for standalone, in-memory table plotting."""

from dataclasses import replace

from PIL import Image
from PySide6.QtCore import QMimeData, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QListWidget, QTableView
import pytest

from petrocontour import theme
from petrocontour.table_dialog import TableDialog, _pick_sheets
from petrocontour.table_input import EXAMPLE, pasted_table
from petrocontour.ui import MainWindow


@pytest.fixture
def desk(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path/"prefs.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(theme, "preferences", lambda: settings)
    main = MainWindow()
    main.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    main.show()
    main._table_dialog = TableDialog(main)
    main._table_dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    main.welcome_tables.click()
    yield main, main._table_dialog
    main.dirty = False
    main.close()
    main.deleteLater()
    app.processEvents()


def test_example_plots_standalone_saves_and_reopens(desk, tmp_path):
    w, d = desk
    assert w.photo is None and d.isVisible()
    d.example_button.click()
    assert d.report.total.count == 240 and d.report.area_mm2 == pytest.approx(4.)
    assert d.output_view.tabs.count() == 7
    for i in range(d.output_view.tabs.count()):
        d.output_view.tabs.setCurrentIndex(i)
        assert not d.grab().isNull()
    folder = tmp_path/"结果"
    d.save_to(folder)
    assert d.open_dir.isVisible()
    for path in ["csd_curve", "粒度频率分布", "累计粒度分布", "各表累计分布对比"]:
        assert (folder/(path+".svg")).is_file()
        with Image.open(folder/(path+".png")) as image:
            assert image.width == 2400 and image.getextrema()[0][0] < 100
    d.close()
    w.table_button.click()
    assert d.report.total.count == 240 and d.isVisible() and not w.dirty
    d.read_files([folder/"merged_measurements.csv"])
    assert len(d.items) == 1 and not d.save.isEnabled()
    d.run_button.click()
    assert d.report.total.count == 240 and d.report.area_mm2 == pytest.approx(4.)


def test_drag_two_sources_preserves_image_and_unsaved_work(desk, tmp_path):
    w, d = desk
    d.close()
    w.open_demo()
    w.dirty = True
    project, image = w.project, w.photo
    paths = [tmp_path/f"视野 {i}.csv" for i in (1, 2)]
    for i, path in enumerate(paths):
        path.write_text(f"ID,Major,Minor\nG1,{200+i},80", encoding="utf8")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.canvas.dropEvent(event)
    assert event.isAccepted() and len(d.items) == 2
    d.editor.unit.setCurrentIndex(d.editor.unit.findData("um"))
    d.editor.area.setText("2.5")
    d.editor.copy.click()
    d.sources.setCurrentRow(1)
    assert d.editor.unit.currentData() == "um" and not d.editor.area.text()
    d.editor.area.setText("1.5")
    d.run_button.click()
    assert d.report.area_mm2 == pytest.approx(4.)
    d.sources.item(1).setCheckState(Qt.CheckState.Unchecked)
    assert d.report is None and not d.save.isEnabled()
    d.calculate()
    assert d.report.total.count == 1 and d.report.area_mm2 == 2.5
    d.close()
    assert w.project is project and w.photo is image and w.dirty


def test_invalid_rows_require_acknowledgement_and_show_source(desk):
    _, d = desk
    d.add_tables([pasted_table("ID,Major,Minor\nA,5,1\nB,3,4\nC,,2\nD,7,2")])
    d.run_button.click()
    assert d.problem_view.isVisible() and d.report is None
    assert "2 行异常" in d.notice.text()
    d.skip.click()
    d.run_button.click()
    assert d.report.total.count == 2 and [x.row for x in d.report.omitted] == [3, 4]
    assert not d.report.csd_rows
    d.setup_btn.click()
    d.editor.unit.setCurrentIndex(d.editor.unit.findData("mm"))
    assert not d.save.isEnabled() and d.report is None
    d.editor.area.setText("2")
    d.calculate()
    assert d.report.csd_rows


def test_switch_to_single_column_then_clear_discards_stale_options(desk):
    _, d = desk
    d.add_tables([pasted_table("A,B,C\n1,25,18\n2,21,19")])
    d.editor.kind.setCurrentIndex(1)
    d.editor.value.setCurrentIndex(d.editor.value.findData(1))
    d.calculate()
    assert d.report.total.p50 == 23 and not d.report.csd_rows
    d.shape.setCurrentIndex(2)
    d.axes.setText("1:2:3")
    d.intervals.setValue(3)
    d.clear.click()
    assert d.intro.isVisible() and not d.run_button.isEnabled()
    assert d.shape.currentIndex() == 0 and d.intervals.value() == 0 and not d.axes.text()
    assert not d.items and d.report is None
    assert d.editor.source is d.editor.raw is d.editor.mapping is None


def test_bad_curve_header_does_not_replace_valid_preview(desk):
    _, d = desk
    d.add_tables([pasted_table("Major,Minor,ID\n10,5,G1\nMid-Int,Ln(nV),Unit\n1,2,mm\n2,3,um")])
    old = d.editor.mapping
    d.editor.header.setValue(3)
    assert d.editor.header.value() == old.header == 1
    assert d.editor.mapping == old
    assert "单位不一致" in d.editor.hint.text()


def test_measurements_view_uses_original_rows_with_converted_units(desk):
    _, d = desk
    d.add_tables([pasted_table("ID,Major(mm),Minor(mm),Status\nA,.2,.1,complete\nB,.4,.1,edge")])
    d.calculate()
    models = [t.model() for t in d.output_view.findChildren(QTableView)]
    measurements = next(m for m in models if m.rows is d.report.grains)
    omitted = next(m for m in models if m.rows is d.report.omitted)
    assert [measurements.index(0, i).data() for i in range(5)] == ["1", "2", "A", "200", "100"]
    assert omitted.index(0, 2).data() == "B"
    assert omitted.index(0, 4).data() == "触边"


def test_select_named_sheets_and_avoid_double_import(desk, monkeypatch):
    _, d = desk
    def accept(dialog):
        dialog.findChild(QListWidget).item(1).setCheckState(Qt.CheckState.Checked)
        return 1

    from petrocontour.window_frame import SurfaceDialog
    monkeypatch.setattr(SurfaceDialog, "exec", accept)
    assert _pick_sheets(d, EXAMPLE, ("One", "Two")) == ("One", "Two")
    monkeypatch.setattr(SurfaceDialog, "exec", lambda self: 0)
    assert _pick_sheets(d, EXAMPLE, ("One", "Two")) == ()
    t = pasted_table("长轴 (mm),短轴 (mm)\n0.8,0.3")
    d.add_tables([t, replace(t, name="重复")])
    assert len(d.items) == 1 and "重复" in d.notice.text()


def test_same_field_duplicate_ids_and_edit_single_setting(desk):
    _, d = desk
    d.add_tables([pasted_table("id,major_mm,minor_mm\na,20,10"),
                  pasted_table("id,major_mm,minor_mm\na,16,8\nb,30,10", "追加")])
    d.editor.area.setText("100")
    d.mode.setCurrentIndex(1)
    d.calculate()
    assert d.problem_view and "1 行异常" in d.notice.text()
    d.skip.click()
    d.shape.setCurrentIndex(2)
    d.axes.setText("1：2：3")
    d.edges.setText("0,15,25,35")
    d.calculate()
    assert d.report.options.axes == (1, 2, 3)
    assert [row["observed_count"] for row in d.report.csd_rows] == [0, 1, 1]
    assert d.report.area_mm2 == 100.
    d.setup_btn.click()
    d.editor.header.setValue(0)
    assert d.report is None and not d.save.isEnabled()
    d.remove.click()
    assert len(d.items) == 1 and d.editor.source is d.items[0][0]


def test_download_example_and_paste_clipboard(desk, tmp_path, monkeypatch):
    _, d = desk
    location = tmp_path/"template.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(location), ""))
    d._template()
    assert location.read_bytes() == EXAMPLE.read_bytes()
    class Clipboard:
        def text(self):
            return "直径(μm)\n5\n10\n30"
    monkeypatch.setattr(QApplication, "clipboard", lambda: Clipboard())
    d.paste_button.click()
    d.run_button.click()
    assert d.report.total.count == 3 and d.report.total.p50 == 10


def test_direct_csd_switches_off_recalculation_and_saves_without_fake_grains(desk, tmp_path):
    _, d = desk
    d.add_tables([pasted_table("Mid-Int,Ln(nV)\n0.35,-2.8\n0.15,1.2\n0.12,Over")])
    assert d.editor.kind.currentData() == "curve"
    assert not d.calculation.isVisible()
    assert not d.editor.area.isEnabled()
    d.calculate()
    assert d.report.sources[0].count == 2
    assert d.output_view.tabs.tabText(0) == "CSD 曲线"
    d.save_to(tmp_path)
    assert (tmp_path/"原表CSD曲线.png").is_file()
    assert not (tmp_path/"merged_measurements.csv").exists()
    d._clear()
    d.add_tables([pasted_table("Size (mm)\n.2\n.4")])
    assert d.calculation.isVisible() and d.editor.area.isEnabled()
