"""Local, interactive worked examples. No lesson reads or modifies the open sample."""

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from .window_frame import SurfaceDialog, WindowBar


# Each example pairs an editable-workflow question with two views of the same schematic.
LESSONS = {
    "scale": (
        "标尺与分析区", "照片上有一段 100 µm 的标尺，怎么用？", ("原图", "标定后"),
        ("在目标矿物中选“斜长石”或自填名称，记录想研究的对象。矿物名称不会改变分割条件。",
         "选“点两端标定比例尺”，分别点击刻线两端，输入 100，单位选 µm。若已知每像素长度，可直接输入。",
         "用“圈定分析区”沿有效样品边缘点选，双击或按 Enter 收尾。把标尺和底部文字留在区外。"),
        "示例中刻线长 200 px，每像素为 0.5 µm。未标定时仍能测量像素尺寸。计算晶体粒度分布（CSD）需要先标定。"),
    "segment": (
        "分割明暗颗粒", "亮颗粒与暗基质对比清楚，怎样开始？", ("原图", "轮廓"),
        ("自动分割提取明暗两组中像素较少的一侧。要区分多种矿物，先在左栏点“多选”，再用“按矿物取样分割”。",
         "例如背景灰度约 60，亮颗粒约 185，可先选亮颗粒，阈值设 140。小于最小面积的连通区会被过滤。",
         "对照原图和分割图。边界不对再调阈值，漏掉少量颗粒可补画。重新分割会替换已有轮廓。"),
        "示意图中有三个亮颗粒。阈值以 0 到 255 的显示灰度为准。高位深原始数值请用“点取多组灰度”。"),
    "gray": (
        "多组灰度取样", "同一张电镜图上有几组代表性灰度怎么办？", ("取样点", "分色预览"),
        ("可先点“多选”勾选矿物。取样时指定下一样点所属矿物，再点颗粒内部。一个矿物可有多个灰度，样点归属可在表中调整。",
         "本例点到 62、82、134，容差为 ±6。灰度 82 会选中 76 至 88。可在表中双击修改样点值。",
         "检查分色预览，设最小面积后点“生成可复核颗粒”。需要单独查看某类时，在结果里勾选该类重算。"),
        "容差重叠时选最近的样点。相同灰度可能对应不同矿物，确认后才用“设置类别”命名。"),
    "review": (
        "修订颗粒", "两个颗粒被连成一块，如何分开？", ("粘连", "沿线细分"),
        ("选中颗粒后点“聚焦”。右击边线加点、右击顶点删除。可从左侧导入 SVG，或在图上按 Ctrl+V 粘贴矢量轮廓。",
         "沿线细分时在两侧各点一次。若晶界不清，用“规则细分”设置宽长比、方向和分段数。网格是试分假设，请逐颗复核。",
         "先选主颗粒，按 Shift 点选其他颗粒，再点“合并所选”。保留间隙可合并分离片段。重算使用修订后的边界。"),
        "合并沿用主颗粒类别。间隙不计面积，片段间距影响等效轴长。修改后可按 Ctrl+Z 撤销。"),
    "areas": (
        "分区复核", "放大后，怎样知道哪一块还没看完？", ("划分区域", "逐区检查"),
        ("分割后按 B 拖框，或从「管理」沿多边形圈出一组。按整颗外接框中心归组，重叠时归先画的区。",
         "「下一颗」跳过已确认颗粒。「确认并继续」只确认当前一颗。点「定位本区」看周围，白框表示当前视野。",
         "「下一块」跳过已全部确认的区，最后检查未分区颗粒。点「全图」看进度，点区号返回。Ctrl+S 保存位置。"),
        "复核区只限制点选和复核列表，不影响分析区和 CSD。跨区合并请切回全图。移除分区会保留所有颗粒。"),
    "scope": (
        "分类与 CSD", "只计算一种矿物，分母会变吗？", ("全部类别", "只选斜长石"),
        ("复核后选中相应颗粒，点“设置类别”指定斜长石。先检查原图，再决定是否确认颗粒。",
         "在结果窗口只勾选斜长石，点“按当前选择重算”。多选时会合并统计，默认试算可包含待复核颗粒。",
         "从“分割预览”点颗粒或双击“逐粒测量”的一行，可回原图修订。定稿前可勾选“仅使用已确认颗粒”。"),
        "面积占比的分母始终是整个有效分析区。触边部分只计区内面积。CSD 使用入档的完整截面。"),
    "groups": (
        "分组晶形", "灰度不同或手选的颗粒怎样分别计算？", ("同一方案", "各组独立校正"),
        ("点「按灰度类别或矿物分组」，用分割时的类别建组。也可按有效区内的整颗平均灰度分组，含下限、不含上限。",
         "先在原图上按 Shift 多选，或筛选后全选。点「复核操作 → 将所选设为晶形组」，在表中选择方案或输入短、中、长轴比。",
         "手选组优先，其次是平均灰度、类别。其余颗粒沿用默认方案。点「应用并重算」，在结果顶部切换合计和单组。"),
        "各组使用同一分析面积和分档。先独立校正，再逐档相加。默认导出合计与各组，晶形假设需要独立依据。"),
    "shape": (
        "三维轴比", "怎样阅读短轴、中轴、长轴的比例？", ("二维截面", "三轴比假设"),
        ("二维测量给出每个截面的宽长比。点“三维轴比”，比较样品和模型的频率曲线，查看候选值。",
         "示例 S∶I∶L 为 1∶2∶4，则短轴/中轴和中轴/长轴都是 0.5。双击候选并重算即可试用该参数。",
         "“轴比分布”对完整截面重复抽样 256 次。分粒级晶形可用来比较不同大小的截面是否适合同一模型。"),
        "抽样频率描述模型选择的稳定性。它不能用来判定单颗晶体的真实三维比例或矿物含量。"),
    "data": (
        "导入已有数据", "已经有标签图或 ImageJ 测量表怎么办？", ("类别掩膜", "测量表"),
        ("想在原图上继续修订时，先打开原图，再选“导入类别或元素掩膜”。图像需已配准，宽高相同，零为背景。",
         "同一图内用 1 和 2 表示两类时，勾选“按不同非零整数值区分类别”。每类按连通区形成颗粒。",
         "已有逐颗数据时，点“测量表作图”导入或粘贴。核对各表的长短轴、单位和视野面积，再合并作图。标签图可选“独立文件分析”。"),
        "类别编号和颗粒编号含义不同。同一矿物可有很多颗，测量表每行应对应一个完整截面。"),
    "save": (
        "保存和接续", "下次怎样接着做，怎样交给同事？", ("保存工程", "保存结果"),
        ("首次导入 A.tif，会在原图旁建立 A.pcproj。按 Ctrl+S 保存修改，再打开原图即可继续上次保存的工程。",
         "按 Ctrl+E 更新 A.tif-PetroContour 中的图表与工程快照。改了轮廓或计算范围后，需要重新保存结果。",
         "contours.svg 是可编辑的纯轮廓，contours.png 使用透明背景。文件名带 numbered 的版本含颗粒编号。"),
        "按 Ctrl+Shift+S 可将当前工程另存为新版本。再次编辑这个独立版本时，用“打开工程”选择它。"),
}


class ExampleDiagram(QWidget):
    """Two-state schematic illustrating the effect of one operation."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(130)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.topic, self.after = "scale", False

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#152032"))
        factor = min(self.width()/510, self.height()/145)
        p.translate((self.width()-510*factor)/2, (self.height()-145*factor)/2)
        p.scale(factor, factor)
        font = p.font()
        font.setPixelSize(14)
        p.setFont(font)
        sky, amber, blue, white = "#92caff", "#f6b979", "#a8bafa", "#f3faf7"

        def text(x, y, content, color=white):
            p.setPen(QColor(color))
            p.drawText(QPointF(x, y), content)

        def line(x1, y1, x2, y2, color=sky):
            p.setPen(QPen(QColor(color), 2))
            p.drawLine(x1, y1, x2, y2)

        def grain(x, y, w, h, color, border=None):
            p.setPen(QPen(QColor(border), 2) if border else Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(x-w, y-h, 2*w, 2*h))

        key, after = self.topic, self.after
        if key == "save":
            text(30, 32, "A.tif     原始照片")
            text(30, 65, "A.pcproj     可编辑工程", sky)
            text(30, 101, "A.tif-PetroContour" if after else "Ctrl + S    更新工程", amber)
            if after:
                line(195, 97, 246, 97)
                text(265, 46, "project.pcproj   工程快照")
                text(265, 76, "segmentation.png   分割图")
                text(265, 106, "csd_table.csv   分箱表")
        elif key == "data" and after:
            for i, row in enumerate([("颗粒编号", "长轴 (mm)", "短轴 (mm)"),
                                     ("G0001", "0.25", "0.14"), ("G0002", "0.31", "0.16")]):
                for j, cell in enumerate(row):
                    text(45 + j*153, 36 + i*40, cell, sky if not i else white)
            line(32, 51, 472, 51)
        elif key == "shape":
            grain(146, 73, 100, 49, "#253f68", sky)
            line(46, 73, 246, 73, white)
            line(146, 24, 146, 122, amber)
            if after:
                line(112, 92, 180, 54, blue)
                text(278, 53, "S  ∶  I  ∶  L    =    1  ∶  2  ∶  4", sky)
                text(278, 90, "S/I  =  0.5      I/L  =  0.5")
            else:
                text(280, 57, "长轴  200 px    短轴  100 px")
                text(280, 90, "截面宽长比    0.50", sky)
        elif key == "groups":
            for i, (name, color, axes) in enumerate((("灰度 82", sky, "1 : 2 : 4"),
                                                   ("灰度 134", amber, "1 : 1 : 1"),
                                                   ("手选组", blue, "1 : 1.5 : 2"))):
                x = 91 + i * 163
                text(x-32, 24, name)
                grain(x, 68, 46, (12, 32, 23)[i], color if after else sky)
                text(x-34, 126, axes if after else "统一拟合", color if after else sky)
        elif key == "areas":
            for n, x in enumerate((24, 226)):
                color = "#54e5bf" if after and not n else amber if after else sky
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(color), 2))
                p.drawRect(x, 36, 182, 92)
                text(x, 25, f"0{n+1}   " + (("已确认 3/3" if not n else "待核  2/3") if after else "复核区"), color)
                for i in range(3):
                    grain(x+36+i*52, 81, 20, 22+i*4, "#344861", color if not n or not i else sky)
            grain(457, 81, 20, 32, "#344861", sky)
            text(431, 25, "未分区")
            if after:
                p.setPen(QPen(QColor(white), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(288, 49, 51, 64)
        elif key == "review":
            left, right = QPainterPath(), QPainterPath()
            left.addEllipse(QRectF(117, 25, 156, 94))
            right.addEllipse(QRectF(243, 19, 140, 106))
            merged = left.united(right)
            p.fillPath(merged, QColor("#345783"))
            if after:
                p.save()
                p.setClipRect(255, 0, 255, 145)
                p.fillPath(merged, QColor("#91643d"))
                p.restore()
                p.save()
                p.setClipPath(merged)
                line(255, 10, 255, 135, white)
                p.restore()
                text(292, 78, "G0002")
            else:
                line(255, 11, 255, 134, amber)
                for y in (11, 134):
                    grain(255, y, 4, 4, amber)
            p.strokePath(merged, QPen(QColor(sky), 1.5))
            text(159, 78, "G0001")
        else:
            colors = (sky, amber, blue)
            p.fillRect(16, 10, 478, 89, QColor("#323d50" if key != "segment" else "#3c3c3c"))
            for i, (x, y, w, h) in enumerate(((106, 53, 50, 27), (242, 55, 66, 34), (390, 50, 59, 26))):
                level = (62, 82, 134)[i]
                shade = QColor(level, level, level) if key == "gray" else "#b9b9b9"
                border = None
                if key == "scope":
                    shade = sky if i != 1 else ("#323d50" if after else amber)
                if key == "data" or (key == "gray" and after):
                    shade = colors[i] if key == "gray" else colors[i % 2]
                if key == "segment" and after:
                    border = sky
                grain(x, y, w, h, shade, border)
                if key == "gray" or key == "data":
                    text(x-10, y+5, str(level if key == "gray" else i%2+1),
                         "#152033" if after or key == "data" else white)
            if key == "scale":
                if after:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor(sky), 2, Qt.PenStyle.DashLine))
                    p.drawRect(23, 16, 464, 77)
                line(32, 120, 232, 120, white)
                for x in (32, 232):
                    line(x, 113, x, 127, amber if after else white)
                text(253, 125, "100 µm    /    200 px  =  0.5 µm/px" if after else "100 µm", sky)
            else:
                text(24, 126, {"segment": "亮颗粒    ≥ 140      ·      三个连通区域",
                               "scope": "斜长石  2 颗" + ("" if after else "      ·      橄榄石  1 颗"),
                               "gray": "灰度取样     62  /  82  /  134      ·      容差 ±6",
                               "data": "0  背景      1  类别一      2  类别二"}[key], sky)
        p.end()


class GuideDialog(SurfaceDialog):
    def __init__(self, parent, topic="scale"):
        super().__init__(parent)
        self.setWindowTitle("操作示例 · PetroContour")
        self.resize(810, 554)
        self.setMinimumSize(730, 516)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 16)
        root.setSpacing(12)
        self.bar = WindowBar(self)
        self.bar.title("操作示例   /   PetroContour")
        root.addWidget(self.bar)
        body = QHBoxLayout()
        body.setSpacing(16)
        root.addLayout(body, 1)
        rail = QVBoxLayout()
        self.list = QListWidget(objectName="lessons")
        self.list.setFixedWidth(169)
        self.list.setAccessibleName("操作示例主题")
        for i, lesson in enumerate(LESSONS.values(), 1):
            self.list.addItem(f"{i:02}    {lesson[0]}")
        rail.addWidget(self.list)
        if hasattr(parent, "open_example"):
            practice = QPushButton("打开练习工程 ↗")
            practice.setAutoDefault(False)
            practice.clicked.connect(self._practice)
            rail.addWidget(practice)
        body.addLayout(rail)
        view = QVBoxLayout()
        view.setSpacing(10)
        body.addLayout(view, 1)
        self.question = QLabel(objectName="section")
        self.question.setWordWrap(True)
        view.addWidget(self.question)
        self.diagram = ExampleDiagram()
        view.addWidget(self.diagram, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("示意图  ·  点击切换", objectName="subtle"), 1)
        view.addLayout(row)
        self.switches = QButtonGroup(self)
        for index in (0, 1):
            item = QPushButton(objectName="guideToggle")
            item.setCheckable(True)
            item.setAutoDefault(False)
            self.switches.addButton(item, index)
            row.addWidget(item)
        self.switches.idClicked.connect(self._stage)
        self.instructions = []
        for i in range(3):
            step = QHBoxLayout()
            number = QLabel(str(i+1), objectName="stepNumber")
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            number.setFixedSize(22, 22)
            step.addWidget(number, 0, Qt.AlignmentFlag.AlignTop)
            instruction = QLabel(objectName="instruction")
            instruction.setWordWrap(True)
            step.addWidget(instruction, 1)
            view.addLayout(step)
            self.instructions.append(instruction)
        self.note = QLabel(objectName="guideNote")
        self.note.setWordWrap(True)
        view.addWidget(self.note)
        self.list.currentRowChanged.connect(self._topic)
        self.select(topic)

    def _practice(self):
        self.close()
        self.parent().open_example()

    def select(self, key):
        self.list.setCurrentRow(tuple(LESSONS).index(key))

    def _topic(self, row):
        if row < 0:
            return
        key = tuple(LESSONS)[row]
        _, question, switches, steps, note = LESSONS[key]
        self.question.setText(question)
        self.diagram.topic = key
        for index, text in enumerate(switches):
            self.switches.button(index).setText(text)
        self.switches.button(1).setChecked(True)
        self._stage(1)
        for widget, text in zip(self.instructions, steps):
            widget.setText(text)
        self.note.setText(note)

    def _stage(self, index):
        self.diagram.after = bool(index)
        self.diagram.update()


def show_guide(owner, topic):
    guide = getattr(owner, "_guide", None)
    if guide is None:
        guide = GuideDialog(owner, topic)
        owner._guide = guide
        if isinstance(owner, QDialog):
            owner.finished.connect(guide.close)
    else:
        guide.select(topic)
    guide.show()
    guide.raise_()
    guide.activateWindow()
    return guide


def guide_button(parent, topic, text="看示例"):
    control = QPushButton(text, objectName="guideLink")
    control.setAutoDefault(False)
    control.setAccessibleName(LESSONS[topic][0] + "操作示例")
    control.setCursor(Qt.CursorShape.PointingHandCursor)
    control.setToolTip("查看分步图解，不会更改当前工程")
    control.clicked.connect(lambda: show_guide(parent, topic))
    return control


def dialog_bar(dialog, title, topic):
    bar = WindowBar(dialog)
    bar.title(title)
    bar.actions.addWidget(guide_button(dialog, topic, "操作示例"))
    QShortcut("F1", dialog, activated=lambda: show_guide(dialog, topic))
    return bar


def form_dialog(parent, title, topic="review", accept="应用"):
    dialog = SurfaceDialog(parent)
    # Leave fields available to the caller immediately after exec(), then
    # release the complete form when control returns to the event loop.
    dialog.finished.connect(dialog.deleteLater)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(405)
    layout = QVBoxLayout(dialog)
    bar = WindowBar(dialog, resizable=False)
    caption = bar.title(title)
    caption.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    bar.actions.addWidget(guide_button(dialog, topic))
    QShortcut("F1", dialog, activated=lambda: show_guide(dialog, topic))
    layout.addWidget(bar)
    form = QFormLayout()
    layout.addLayout(form)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(accept)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog, form
