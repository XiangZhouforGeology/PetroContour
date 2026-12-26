"""User actions connecting the original photo, editable contours and project results."""

from dataclasses import replace
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import Qt, QSignalBlocker, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QLabel, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
)

from .canvas import prepare_paths
from .core import Polygon, ReviewCache
from .tasks import Worker
from .minerals import mineral_picker
from .window_frame import SurfaceDialog
from .project_output import default_directory, save_results


class _Busy(SurfaceDialog):
    def reject(self):
        # A write already in progress must finish. Read-only jobs may cancel.
        if self.cancel_button is not None:
            self.task.stop.set()
            self.cancel_button.setEnabled(False)
            self.description.setText("正在取消…")

    @Slot(str, int, int)
    def stage(self, stage, done, total):
        if not self.task.stop.is_set():
            self.description.setText(stage)
            self.bar.setRange(0, total)
            self.bar.setValue(done)
            self.bar.setTextVisible(bool(total))


def run_task(parent, message, work, *, error_title="操作未完成", cancellable=False):
    start = perf_counter()
    task = Worker(work)
    task.start()
    # Avoid flashing a second window for small photos. Connect before testing
    # isFinished so even a worker finishing during construction cannot strand it.
    if not task.wait(25):
        dialog = _Busy(parent)
        if parent.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
            dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.setWindowTitle("PetroContour")
        dialog.setMinimumWidth(365)
        layout = QVBoxLayout(dialog)
        dialog.task = task
        dialog.description = QLabel(message)
        dialog.bar = QProgressBar(minimum=0, maximum=0, textVisible=False)
        dialog.cancel_button = None
        layout.addWidget(dialog.description)
        layout.addWidget(dialog.bar)
        if cancellable:
            dialog.cancel_button = QPushButton("取消")
            dialog.cancel_button.clicked.connect(dialog.reject)
            layout.addWidget(dialog.cancel_button)
        task.progress.connect(dialog.stage, Qt.ConnectionType.QueuedConnection)
        task.finished.connect(dialog.accept, Qt.ConnectionType.QueuedConnection)
        if not task.isFinished():
            dialog.exec()
        task.wait()
        dialog.deleteLater()
    runner = getattr(parent, "runner", None)
    if runner is not None:
        specimen = parent.project.specimen if parent.project else ""
        if message.startswith("正在读取原图") or message.startswith("正在读取工程"):
            specimen = ""
        state = "已取消" if task.stop.is_set() else "未完成" if task.error else "已完成"
        runner.remember(message.removeprefix("正在").rstrip("…"), specimen, state,
                        perf_counter()-start, task.error or "")
    if task.stop.is_set():
        return None
    if task.error is not None:
        if error_title is None:
            raise ValueError(task.error)
        QMessageBox.warning(parent, error_title, task.error)
        return None
    return task.result


class WorkbenchMixin:
    def _show_annotations(self):
        if self.layer.currentData() == "original":
            self.layer.setCurrentIndex(1)

    def _start_redraw(self):
        grain = self._review_grain()
        if not grain:
            return
        self._show_annotations()
        self._redraw_id = grain.id
        self.canvas.set_mode("redraw")
        self.canvas.setFocus()
        self.mode_hint.setText(f"重新圈定 {grain.id} · 新边界替换旧轮廓及孔洞")

    def _finish_redraw(self, points):
        grain = self._review_grain()
        if not grain or grain.id != getattr(self, "_redraw_id", None):
            self.notice("所选颗粒已变化，原轮廓保留。")
            self.set_mode("select")
            return
        from .review_geometry import pixel_area

        try:
            polygon = Polygon(points)
            if not pixel_area(polygon, *self.photo.image.size):
                raise ValueError("新轮廓未覆盖有效像素，原轮廓保留。")
        except ValueError as error:
            self.fail("无法重新圈定", error)
            return
        self._replace_review_grains(grain, {grain.id}, (polygon,), f"重新圈定 {grain.id}，已更新待复核轮廓。")

    def _assign_category(self):
        if not self.project or not self.selection:
            return
        selected = set(self._selected_review_ids()) or {self.selection}
        dialog, form = self._form("设置颗粒类别", "scope")
        choice = mineral_picker([*self.project.targets, *(g.category for g in self.project.grains)])
        choice.setAccessibleName("所选颗粒类别")
        choice.setToolTip("选已有类别、常见矿物或输入新类别。变更只作用于所选颗粒。")
        choice.setCurrentIndex(choice.findText(self._review_grain().category))
        choice.lineEdit().setPlaceholderText("选择矿物或输入类别")
        choice.setMinimumWidth(212)
        form.addRow(f"为所选 {len(selected)} 颗设置类别", choice)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._set_categories(selected, choice.currentText().strip())

    def _set_categories(self, selected, name):
        if len(name) > 80 or not name.strip():
            self.notice("类别需要 1 到 80 个字符。")
            return
        grains = [replace(g, category=name) if g.id in selected else g for g in self.project.grains]
        if grains != self.project.grains:
            self._record_revision(f"设置类别 · {name}")
            self.project.grains = grains
            self._refresh_annotations()
            self.notice(f"已将 {len(selected)} 颗归入「{name}」。请在结果页核对计算范围。")

    def _segment_settings(self):
        if not self.project:
            return
        from .csd_segmentation import SegmentationConfig
        from .segmentation import segment_photo

        dialog, form = self._form("按亮度或颜色分割", "segment")
        previous = self.project.segmentation
        method = QComboBox()
        for text, key in [("亮颗粒 · 灰度 ≥ 阈值", "bright"), ("暗颗粒 · 灰度 ≤ 阈值", "dark"),
                          ("暖色颗粒 · 红蓝差 ≥ 阈值", "warm")]:
            method.addItem(text, key)
        method.setCurrentIndex(max(0, method.findData(previous.get("method"))))
        threshold = QSpinBox(minimum=0, maximum=255, value=145)

        def change():
            threshold.setMinimum(int(method.currentData() == "warm"))
            threshold.setValue({"bright": 145, "dark": 65, "warm": 45}[method.currentData()])

        method.currentIndexChanged.connect(change)
        change()
        minimum = QSpinBox(minimum=1, maximum=50_000_000, value=20)
        maximum = QSpinBox(minimum=0, maximum=50_000_000, value=0)
        maximum.setSpecialValueText("不限制")
        median = QComboBox()
        for k in (1, 3, 5, 7):
            median.addItem("关闭" if k == 1 else f"{k} × {k}", k)
        median.setCurrentIndex(1)
        for field, key in ((threshold, "threshold"), (minimum, "min_area_px"), (maximum, "max_area_px")):
            if type(previous.get(key)) is int:
                field.setValue(max(field.minimum(), min(previous[key], field.maximum())))
        if previous.get("median_kernel") in (1, 3, 5, 7):
            median.setCurrentIndex(median.findData(previous["median_kernel"]))
        form.addRow("寻找目标", method)
        target = QComboBox()
        target.addItem("按明暗或颜色命名")
        target.addItems(self.project.targets)
        if self.project.targets:
            form.addRow("候选归属", target)
        form.addRow("阈值（0 到 255）", threshold)
        form.addRow("最小面积（px²）", minimum)
        form.addRow("最大面积（px²）", maximum)
        form.addRow("中值去噪", median)
        form.addRow(QLabel("按显示灰度分割。高位深原始数值请用灰度取样。", wordWrap=True))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if 0 < maximum.value() < minimum.value():
                self.fail("面积范围无效", "最大面积不能小于最小面积。")
                return
            config = SegmentationConfig(method.currentData(), threshold.value(), minimum.value(),
                                        maximum.value() or None, median.currentData())
            name = target.currentText() if target.currentIndex() > 0 else ""
            display, roi = self._display, self.project.roi
            self._run_segmentation(lambda: segment_photo(display, roi, config, target=name), background=True)

    def _automatic(self, *, background=False):
        if self.project:
            # Only the raw, deterministic extraction is reusable. Never copy
            # edited outlines or reviewed flags into a new segmentation.
            roi = self.project.roi
            display = self._display
            previous = self._automatic_source
            extracted = None

            def extract():
                nonlocal extracted
                from .segmentation import segment_photo

                if previous is not None and previous[0] is roi:
                    return previous[1], dict(previous[2])
                outlines, settings = segment_photo(display, roi)
                extracted = roi, outlines, dict(settings)
                return outlines, settings

            def remember():
                if extracted is not None:
                    self._automatic_source = extracted

            return self._run_segmentation(extract, accepted=remember, background=background)

    def _import_masks(self):
        if not self.project:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择与原图已配准的类别或元素掩膜", str(self.photo.path.parent),
            "单通道掩膜 (*.png *.tif *.tiff *.bmp)",
        )
        if not paths:
            return
        dialog, form = self._form("导入分割掩膜", "data")
        form.addRow(QLabel(f"{len(paths)} 个文件 · 必须已配准且与原图同尺寸。", wordWrap=True))
        form.addRow(QLabel("零值为背景。默认每个文件的非零像素为一类。", wordWrap=True))
        by_value = QCheckBox("按不同非零整数值区分类别")
        form.addRow(by_value)
        minimum = QSpinBox(minimum=1, maximum=50_000_000, value=1)
        form.addRow("最小面积（px²）", minimum)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            args = list(map(Path, paths)), self.photo.image.size, self.project.roi, minimum.value()
            split = by_value.isChecked()
            from .segmentation import segment_maps

            self._run_segmentation(lambda: segment_maps(*args, by_value=split), background=True)

    def _apply_samples(self, dialog):
        from .segmentation import segment_samples

        row = dialog.table.currentRow() if dialog.scope.currentData() == "selected" else None
        args = dialog.result, [(s.x, s.y) for s in dialog.samples], dialog.minimum.value(), row
        targets = [s.mineral for s in dialog.samples]
        return self._run_segmentation(lambda: segment_samples(*args, targets=targets), parent=dialog)

    def _run_segmentation(self, extract, *, parent=None, accepted=None, background=False):
        if not self.project:
            return
        if self.runner.active:
            self.notice("已有计算在运行。请等待完成或取消当前任务。")
            return False
        parent = parent or self
        if self.project.grains and QMessageBox.question(
            parent, "重新分割当前工程",
            f"重新分割会替换当前 {len(self.project.grains)} 个轮廓和复核记录，可撤销。\n"
            "手选晶形组会清除，灰度区间和类别分组会保留。\n"
            "只想按现有修订重算，请取消后点“查看结果”。\n继续重新分割吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        self._metadata_edited()
        size = self.photo.image.size
        project = self.project
        snapshot = replace(project, grains=list(project.grains), segmentation=dict(project.segmentation))
        cache = ReviewCache()

        def segment():
            from .analysis_session import compute_results
            from .review_queue import prepare_review
            from .segmentation import apply_segmentation

            outlines, settings = extract()
            cache.seed(outlines)
            replacement = apply_segmentation(snapshot, outlines, settings)
            result = compute_results(replacement, size, cache=cache)
            review = prepare_review(replacement, size, cache, result.analysis)
            return result, prepare_paths(replacement.grains, size), review

        def current():
            # Browsing can move a review cursor without changing the data.
            return (self.project is project and not self.canvas._draft and self.canvas._edit is None
                    and self.canvas._area_drag is None and project.review_areas.regions == snapshot.review_areas.regions
                    and replace(project, review_areas=snapshot.review_areas) == snapshot)

        def finish(payload):
            message = self._accept_segmentation(*payload, cache)
            if accepted is not None:
                accepted()
            return message

        if parent is self:
            return self.runner.submit("分割与测量", segment, current, finish,
                                      background=background and size[0]*size[1] >= 1_000_000)
        payload = run_task(parent, "正在分割原图、测量颗粒并计算晶体粒度分布…", segment, cancellable=True)
        if payload is not None and current():
            self.notice(finish(payload))
            return True
        return False

    def _accept_segmentation(self, result, paths, review, cache):
        project = self.project
        self._record_revision("重新分割并计算")
        self._review_cache = cache
        updated = result.project
        project.grains, project.next_id = list(updated.grains), updated.next_id
        project.segmentation, project.options = updated.segmentation, updated.options
        self._reset_filters()
        self.layer.setCurrentIndex(1)
        self.inspector_tabs.button(0).click()
        self.set_mode("select")
        self.selection = None
        self._refresh_annotations(prepared=paths, resume=True)
        updated.review_areas = project.review_areas
        self._last_result = result
        self.update_timer.stop()
        self.recalculate(prepared=review)
        summary = result.analysis.summary
        minimum = project.segmentation.get("min_area_px")
        cutoff = f"最小面积 {minimum} px² · " if minimum else ""
        return (f"分割完成 · {cutoff}{len(project.grains):,} 个轮廓，完整 {summary.complete_count:,} 个。"
                + (result.note or "点击颗粒复核，或查看结果。"))

    def _reset_filters(self):
        for field in (self.review_search, self.review_area_min, self.review_area_max):
            with QSignalBlocker(field):
                field.clear()
        for field in (self.review_status, self.review_order):
            with QSignalBlocker(field):
                field.setCurrentIndex(0)
        with QSignalBlocker(self.review_flag_filter):
            self.review_flag_filter.setChecked(False)
        self._review_selection_project = None

    def _results_for(self, options, parent):
        from .analysis_session import compute_results

        if self._last_result and options == self.project.options and self._last_result.project == self.project:
            return self._last_result
        size = self.photo.image.size
        snapshot = replace(self.project, options=options, grains=list(self.project.grains))
        cache = self._review_cache.fork()
        result = run_task(parent, "正在根据当前轮廓、类别与标尺重算…",
                          lambda: compute_results(snapshot, size, cache=cache), cancellable=True)
        if result is not None:
            if options != self.project.options:
                self._record_revision("修改结果范围与晶形参数")
                self.project.options = options
            self._last_result = result
            self._update_result_state()
        return result

    def _edit_project_groups(self, *, selected=False):
        if not self.project or not self.project.grains:
            self.notice("请先分割或导入轮廓。")
            return
        from .shape_dialog import ShapeGroupDialog

        self._metadata_edited()
        dialog = ShapeGroupDialog(self, self, self.project.options, use_selection=selected)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if self._results_for(dialog.options, self) is not None:
                self._view_results()
        dialog.deleteLater()

    def _view_results(self):
        if not self.project or not self.project.grains:
            self.notice("请先自动分割、导入掩膜或圈定颗粒。")
            return
        from .analysis_session import scoped_grains
        from .result_view import ResultDialog

        self._metadata_edited()
        options = self.project.options
        if not scoped_grains(self.project):
            if QMessageBox.question(
                self, "计算范围为空", "原选择中已没有颗粒。是否改用所有类别并包含待复核轮廓试算？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
            options = replace(options, categories=(), confirmed_only=False)
        result = self._results_for(options, self)
        if result:
            dialog = ResultDialog(self, result)
            dialog.exec()
            self.set_mode("select")
            self._show_annotations()
            if dialog.focus_grain:
                self._select(dialog.focus_grain)
                self.review_focus_selected()
            dialog.deleteLater()

    def _save_current_results(self):
        if self.project and self.project.grains:
            self._metadata_edited()
            result = self._results_for(self.project.options, self)
            if result is not None:
                self._save_result(result, self)

    def _show_vector_location(self):
        from PySide6.QtCore import QDir, QProcess, QUrl
        from PySide6.QtGui import QDesktopServices

        path = self._saved_vector
        if not path.is_file():
            self.notice("文件已被移动，请重新保存或导出 SVG。")
            return
        started, _ = QProcess.startDetached("explorer.exe", ["/select,", QDir.toNativeSeparators(str(path))])
        if not started:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _remember_vector(self, path):
        self._saved_vector = path
        self.vector_location.setToolTip(str(path))
        self.vector_location.show()

    def _save_svg(self, *, parent=None, grains=None, labels=False):
        if not self.project:
            return
        from .analysis_session import scoped_grains
        from .outline_export import save_vector

        parent = parent or self
        grains = scoped_grains(self.project) if grains is None else tuple(grains)
        if not grains:
            self.notice("当前范围没有可导出的轮廓。请检查类别和确认条件。")
            return
        suffix = "-带编号" if labels else ""
        default = self.photo.path.with_name(f"{self.photo.path.stem}-可编辑轮廓{suffix}.svg")
        name, _ = QFileDialog.getSaveFileName(parent, f"另存 {len(grains)} 颗独立轮廓", str(default),
                                              "可编辑矢量轮廓 (*.svg)")
        destination = self._destination(name, ".svg") if name else None
        if not destination:
            return
        size = self.photo.image.size
        saved = run_task(parent, "正在写入逐颗可编辑的矢量路径…",
                         lambda: save_vector(destination, grains, size, labels))
        if saved:
            self._remember_vector(saved)
            self.notice(f"已另存 {len(grains)} 颗独立轮廓 · {saved}")
        return saved

    def _save_result(self, result, parent):
        if result.project != self.project:
            self.notice("工程已变化，请重新计算后保存。")
            return None
        folder = default_directory(self.photo.path)
        if self.project_path and self.project_path.parent == self.photo.path.parent and not self._is_demo:
            try:
                if self.dirty or self._file_stamp(self.project_path) != self._project_stamp:
                    self._write_project(self.project_path)
            except (OSError, ValueError) as error:
                self.fail("工程未保存，未更新结果", error)
                return None
        if self._is_demo:
            chosen = QFileDialog.getExistingDirectory(parent, "选择演示结果的保存位置")
            if not chosen:
                return None
            folder = Path(chosen) / folder.name
        image = self._display
        written = run_task(parent, "正在保存工程、分割图、测量表和本次计算…", lambda: save_results(result, image, folder))
        if written is None:
            chosen = QFileDialog.getExistingDirectory(parent, "可另选可写位置保存结果")
            if chosen:
                target = Path(chosen) / folder.name
                written = run_task(parent, "正在保存结果…", lambda: save_results(result, image, target))
        if written:
            if self.project_path is None or self.project_path.resolve() == (written / "project.pcproj").resolve():
                self._track_project(written / "project.pcproj")
                self.dirty = False
                self._title()
            from .outline_export import EDITABLE
            self._remember_vector(written / EDITABLE)
            self.notice(f"已保存 · 用 CorelDRAW 导入「{EDITABLE}」或带编号版 · {written}")
        return written

    def _update_result_state(self):
        grains = bool(self.project and self.project.grains)
        self.export_btn.setEnabled(grains)
        self.results_btn.setEnabled(grains)
        self.results_btn.setText("查看结果" if self._last_result or not grains else "重算并查看结果")
        if self.project:
            self.group_settings.setEnabled(grains)
            count = len(self.project.options.groups)
            self.group_settings.setText(f"分组晶形 · {count}" if count else "分组晶形…")
            self.scope_info.setVisible(grains)
            self.export_btn.setToolTip("保存结果含逐颗可编辑的 SVG、透明 PNG 及测量结果。保存后可点击「定位 SVG」。\n"
                                       + str(default_directory(self.photo.path)))
            options = self.project.options
            mode = "仅已确认" if options.confirmed_only else "含待复核" if any(
                not g.confirmed for g in self.project.grains) else "全部已确认"
            categories = "、".join(options.categories) or "全部类别"
            if len(categories) > 30:
                categories = f"已选 {len(options.categories)} 类"
            self.scope_info.setText(f"结果范围  ·  {categories}  ·  {mode}")
            self.scope_info.setToolTip("上方统计为全部分割。点击查看结果可调整纳入范围。")
