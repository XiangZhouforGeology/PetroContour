"""Editable target selection. A research target is not an inferred mineral label."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QCompleter, QSizePolicy


MINERALS = (
    "斜长石", "钾长石", "碱性长石", "石英", "橄榄石", "单斜辉石", "斜方辉石", "普通辉石",
    "透辉石", "角闪石", "普通角闪石", "黑云母", "白云母", "霞石", "白榴石", "石榴子石",
    "绿帘石", "绿泥石", "蛇纹石", "方解石", "白云石", "磷灰石", "锆石", "榍石",
    "磁铁矿", "钛铁矿", "赤铁矿", "黄铁矿", "铬铁矿", "尖晶石", "金红石", "独居石",
)


def mineral_picker(extra=()):
    combo = QComboBox(objectName="mineralPicker")
    combo.setAccessibleName("目标矿物，可选择或输入")
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    combo.setMaxVisibleItems(12)
    combo.addItems(list(dict.fromkeys(name for name in (*extra, *MINERALS) if name)))
    combo.setCurrentIndex(-1)
    combo.lineEdit().setPlaceholderText("目标矿物 · 选择或输入")
    combo.lineEdit().setClearButtonEnabled(True)
    combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
    combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    combo.setToolTip("输入“辉石”等关键字，或自行命名。目标仅作记录，颗粒分类请用右侧“设置类别”。")
    return combo
