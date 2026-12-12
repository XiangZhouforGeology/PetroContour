"""Editable target selection. A research target is not an inferred mineral label."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QCompleter, QLineEdit, QSizePolicy

from .controls import GlyphButton


MINERALS = (
    "斜长石", "钾长石", "碱性长石", "石英", "橄榄石", "单斜辉石", "斜方辉石", "普通辉石",
    "透辉石", "角闪石", "普通角闪石", "黑云母", "白云母", "霞石", "白榴石", "石榴子石",
    "绿帘石", "绿泥石", "蛇纹石", "方解石", "白云石", "磷灰石", "锆石", "榍石",
    "磁铁矿", "钛铁矿", "赤铁矿", "黄铁矿", "铬铁矿", "尖晶石", "金红石", "独居石",
)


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
    combo.setToolTip("输入“辉石”等关键字，或自行命名。目标仅作记录，颗粒分类请用右侧“设置类别”。")
    return combo
