"""Editable target selection. A research target is not an inferred mineral label."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QCompleter, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .controls import FieldHelp, GlyphButton, option_help
from .guides import form_dialog
from .project import target_names
from .mineral_notes import MINERAL_NOTES


MINERALS = tuple(MINERAL_NOTES)


class _MineralEdit(QLineEdit):
    def __init__(self, combo):
        super().__init__(combo)
        self.clear_button = GlyphButton("清空名称", self, clear=True)
        self.clear_button.setObjectName("clearMineral")
        self.clear_button.hide()
        self.textChanged.connect(lambda text: self.clear_button.setVisible(bool(text)))
        self.clear_button.clicked.connect(self._reset)
        self.setTextMargins(0, 0, 22, 0)

    def _reset(self):
        self.parentWidget().setCurrentIndex(-1)
        self.clear()
        self.setFocus()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if (not self.text() and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            # Clicking the empty prompt should offer choices and still accept typing.
            completer = self.parentWidget().completer()
            completer.setCompletionPrefix("")
            completer.complete()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        side = min(22, self.height())
        self.clear_button.setFixedSize(side, side)
        self.clear_button.move(self.width() - side, (self.height() - side) // 2)


def mineral_picker(extra=()):
    combo = QComboBox(objectName="mineralPicker")
    combo.setAccessibleName("目标矿物，可选择或输入")
    combo.setLineEdit(_MineralEdit(combo))
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    combo.setMaxVisibleItems(12)
    combo.addItems(list(dict.fromkeys(name for name in (*extra, *MINERALS) if name)))
    combo.setCurrentIndex(-1)
    combo.lineEdit().setPlaceholderText("目标矿物或元素")
    combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
    combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    combo.completer().setMaxVisibleItems(combo.maxVisibleItems())
    # The search popup is a separate window. Inherit the same theme and scroll bar as the full list.
    popup = combo.completer().popup()
    combo.view().setMinimumWidth(218)
    popup.setMinimumWidth(218)
    popup.setParent(combo, popup.windowFlags())
    combo.setToolTip("点击名称选择，点行末 ⓘ 查看说明。也可输入“辉石”筛选，或自行命名。颗粒分类请用右侧“设置类别”。")
    return option_help(combo, "target")


def choose_targets(owner):
    dialog, form = form_dialog(owner, "多选目标矿物或元素", "gray", "应用目标")
    dialog.setMinimumWidth(428)
    form.addRow(QLabel("勾选后，在“按矿物取样分割”中给每个目标指定样点。", wordWrap=True))
    find = QLineEdit(placeholderText="搜索矿物，或添加自定义名称", maxLength=80)
    create = QPushButton("添加")
    create.setAutoDefault(False)
    search = QHBoxLayout()
    search.addWidget(find)
    search.addWidget(create)
    form.addRow(search)
    body = QWidget()
    rows = QVBoxLayout(body)
    rows.setSpacing(2)
    rows.setContentsMargins(6, 0, 8, 0)
    rows.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll = QScrollArea(widgetResizable=True)
    scroll.setFixedHeight(min(316, max(172, owner.screen().availableGeometry().height() - 325)))
    scroll.setWidget(body)
    form.addRow(scroll)
    summary = QLabel(wordWrap=True, objectName="subtle", textFormat=Qt.TextFormat.PlainText)
    form.addRow(summary)
    selected = target_names(owner.target.currentText())
    boxes = {}

    def names():
        return [name for name, box in boxes.items() if box.isChecked()]

    def refresh():
        labels = names()
        summary.setText(f"已选 {len(labels)} 项  ·  " + ("、".join(labels[:5]) or "不指定矿物")
                        + ("…" if len(labels) > 5 else ""))
        summary.setToolTip("、".join(labels))
        for name, box in boxes.items():
            box.parentWidget().setVisible(find.text().strip().casefold() in name.casefold())

    def add(name, checked):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(3, 1, 4, 1)
        box = QCheckBox(name.replace("&", "&&"), checked=checked)
        box.setToolTip(name)
        box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        boxes[name] = box
        layout.addWidget(box, 1)
        box.toggled.connect(refresh)
        info = GlyphButton(f"了解{name}", row)
        info.clicked.connect(lambda: FieldHelp(dialog, "target", name).open())
        layout.addWidget(info)
        rows.addWidget(row)

    def custom():
        for name in target_names(find.text()):
            if name not in boxes:
                add(name, True)
            boxes[name].setChecked(True)
        find.clear()
        refresh()

    for name in dict.fromkeys((*selected, *MINERALS)):
        add(name, name in selected)
    find.textChanged.connect(refresh)
    create.clicked.connect(custom)
    refresh()
    if dialog.exec() == QDialog.DialogCode.Accepted:
        owner.target.setCurrentIndex(-1)
        owner.target.setEditText("、".join(names()))
        owner.target.lineEdit().setCursorPosition(0)
    dialog.deleteLater()
