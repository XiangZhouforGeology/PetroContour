"""Editable target selection. A research target is not an inferred mineral label."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QCompleter, QLineEdit, QSizePolicy

from .controls import GlyphButton, option_help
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
    popup.setParent(combo, popup.windowFlags())
    combo.setToolTip("点击名称选择，点行末 ⓘ 查看说明。也可输入“辉石”筛选，或自行命名。颗粒分类请用右侧“设置类别”。")
    return option_help(combo, "target")
