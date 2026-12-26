"""Clipboard and file interchange for the review workbench."""

from pathlib import Path

from PySide6.QtCore import QMimeData, QSignalBlocker
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout,
    QLabel, QMenu, QPushButton, QToolButton,
)

from .outline_export import contour_svg
from .outline_preview import OutlinePreview
from .vector_input import MAX_BYTES, position_vectors, read_vectors


def read_file(path):
    with Path(path).open("rb") as source:
        return source.read(MAX_BYTES + 1)


def clipboard_vectors(mime):
    for fmt in mime.formats():
        if "svg" in fmt.casefold():
            return bytes(mime.data(fmt)).rstrip(b"\x00")
    if mime.hasUrls() and len(mime.urls()) == 1:
        url = mime.urls()[0]
        if url.isLocalFile() and url.toLocalFile().lower().endswith(".svg"):
            return read_file(url.toLocalFile())
    if mime.hasText() and mime.text().strip():
        return mime.text()
    raise ValueError("剪贴板中未找到 SVG 或两列坐标。可从绘图软件另存 SVG，再点“导入 SVG”。")


class VectorDialog(OutlinePreview):
    def __init__(self, owner, vectors):
        super().__init__(owner, "矢量轮廓定位", "追加到工程")
        self.vectors = vectors
        self.form.addRow(QLabel("匹配原图坐标", objectName="section"))
        w, h = self.size_px
        source = "未指定" if not vectors.size else f"{vectors.size[0]:g} × {vectors.size[1]:g}"
        self.form.addRow(QLabel(f"原图 {w} × {h} px\n矢量画布 {source} · {len(vectors.items)} 个轮廓", wordWrap=True))
        self.scale = QDoubleSpinBox(decimals=9, minimum=.000000001, maximum=100000, value=1, singleStep=.05)
        self.dx, self.dy = [QDoubleSpinBox(decimals=4, minimum=-1e8, maximum=1e8, suffix=" px") for _ in range(2)]
        self.form.addRow("等比缩放", self.scale)
        self.form.addRow("右移 X", self.dx)
        self.form.addRow("下移 Y", self.dy)
        align = QHBoxLayout()
        fit = QPushButton("匹配画布")
        fit.setEnabled(bool(vectors.size))
        fit.clicked.connect(self.match)
        align.addWidget(fit)
        center = QPushButton("放至视野中心")
        center.clicked.connect(self.center)
        align.addWidget(center)
        self.form.addRow(align)
        self.category = QComboBox()
        self.category.addItem("沿用原类别或标为导入轮廓", "")
        for name in owner.project.targets:
            self.category.addItem(name, name)
        self.form.addRow("归属", self.category)
        for field in (self.dx, self.dy, self.scale):
            field.valueChanged.connect(self.queue)
        self.category.currentIndexChanged.connect(self.queue)
        self.form.addRow(QLabel("只导入闭合轮廓。曲线会转为可编辑顶点，原有颗粒保留。"
                               "请核对位置和比例，避免重复计数。", wordWrap=True, objectName="subtle"))
        self.refresh()

    def _set(self, scale, x, y):
        for widget, value in ((self.scale, scale), (self.dx, x), (self.dy, y)):
            with QSignalBlocker(widget):
                widget.setValue(value)
        self.refresh()
        self.preview.fit_image()

    def match(self):
        w, h = self.vectors.size
        width, height = self.size_px
        factor = min(width / w, height / h)
        self._set(factor, (width - w * factor) / 2, (height - h * factor) / 2)

    def center(self):
        x, y = self.owner.canvas.view_position().center
        left = top = float("inf")
        right = bottom = -float("inf")
        for _, polygon in self.vectors.items:
            xx, yy = zip(*polygon.exterior_points)
            left, top = min(left, min(xx)), min(top, min(yy))
            right, bottom = max(right, max(xx)), max(bottom, max(yy))
        s = self.scale.value()
        self._set(s, x - (left+right)*s/2, y - (top+bottom)*s/2)

    def calculate(self):
        args = self.vectors, self.size_px, self.scale.value(), (self.dx.value(), self.dy.value()), self.category.currentData()
        if len(self.vectors.items) >= 512:
            from .canvas import prepare_paths
            from .core import Grain
            from .workbench import run_task

            def prepare():
                items = position_vectors(*args)
                grains = [Grain(str(i), p, False, category=name) for i, (name, p) in enumerate(items)]
                return items, prepare_paths(grains, args[1])

            result = run_task(self if self.isVisible() else self.owner, "正在生成轮廓预览…", prepare,
                              cancellable=True, error_title=None)
            if result is None:
                return [], "已取消预览。调整位置后可重试。"
            items, self.prepared = result
        else:
            items = position_vectors(*args)
        text = f"新增 {len(items)} 颗 · 待复核"
        if self.vectors.open_paths or self.vectors.ignored:
            text += f"\n已跳过开放路径 {self.vectors.open_paths} 条，其他对象 {self.vectors.ignored} 个。"
        return items, text

    def focus(self):
        self.preview.fit_image()


class VectorReviewMixin:
    def _build_vector_tools(self, layout):
        self.vector_btn = QToolButton(objectName="moreTools")
        self.vector_btn.setText("导入 / 粘贴矢量轮廓")
        self.vector_btn.setToolTip("导入 SVG 文件、复制轮廓，或在图上按 Ctrl+V 粘贴闭合路径及 X、Y 坐标。")
        self.vector_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.vector_btn)
        menu.addAction("导入 SVG 或坐标文件…", self._import_vector_file)
        menu.addAction("粘贴 SVG 或两列坐标    Ctrl+V", self._paste_vectors)
        menu.addAction("复制所选为 SVG    Ctrl+C", self._copy_vectors)
        self.vector_btn.setMenu(menu)
        layout.addWidget(self.vector_btn)

    def _import_vector_file(self):
        if self.project:
            name, _ = QFileDialog.getOpenFileName(self, "导入闭合矢量轮廓", str(self.photo.path.parent),
                                                 "矢量轮廓 (*.svg *.tsv *.txt *.csv)")
            if name:
                self._receive_vectors(lambda: read_file(name))

    def _paste_vectors(self):
        if self.project:
            self._receive_vectors(lambda: clipboard_vectors(QApplication.clipboard().mimeData()))

    def _copy_vectors(self):
        if not self.project or not self.selection:
            self.notice("请先选择要复制的颗粒。")
            return
        keys = {*self._selected_review_ids(), self.selection}
        grains = [g for g in self.project.grains if g.id in keys]
        size = self.photo.image.size
        if len(grains) >= 512:
            from .workbench import run_task

            data = run_task(self, "正在生成 SVG 轮廓…", lambda: contour_svg(grains, size), cancellable=True)
            if data is None:
                return
        else:
            data = contour_svg(grains, size)
        mime = QMimeData()
        mime.setData("image/svg+xml", data)
        mime.setText(data.decode("utf-8"))
        QApplication.clipboard().setMimeData(mime)
        self.notice(f"已复制 {len(grains)} 个 SVG 轮廓。支持接收 SVG 的软件可直接粘贴。")

    def _receive_vectors(self, read):
        try:
            from .workbench import run_task

            data = read()
            if len(data) > 1024 * 1024:
                vectors = run_task(self, "正在读取矢量轮廓…", lambda: read_vectors(data),
                                   cancellable=True, error_title=None)
                if vectors is None:
                    return
            else:
                vectors = read_vectors(data)
        except (ValueError, OSError, RuntimeError) as error:
            self.fail("无法导入矢量轮廓", error)
            return
        dialog = VectorDialog(self, vectors)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.items:
            self._record_revision(f"追加 {len(dialog.items)} 个矢量轮廓")
            added = [self.project.add_grain(p, confirmed=False, category=name).id for name, p in dialog.items]
            self._reset_filters()
            self.set_mode("select")
            self.selection = added[0]
            if not self._refresh_annotations():
                self.update_timer.stop()
                self.recalculate()
            if self._review_scope_ids is not None and not self._review_scope_ids.issuperset(added):
                self._switch_area(None)
            self._select(added[0])
            self._select_review_row(added[0], added)
            self.canvas.set_selected(added[0], added)
            self.canvas.fit_grains(added)
            self._refresh_details()
            self.notice(f"已追加 {len(added)} 个待复核轮廓。请检查重叠和结果范围，可撤销。")
        dialog.deleteLater()
