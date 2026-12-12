STYLESHEET = """
* { font-family: "Microsoft YaHei UI", "Segoe UI"; color: #e5eeeb; }
QMainWindow, QWidget#workspace, QDialog { background: #111918; }
QMenu::item:selected { background: #2c4741; }
QMenu::item:disabled { color: #768c84; }
QMenu { background: #182623; border: 1px solid #38514b; padding: 5px; }
QMenu::item { padding: 7px 22px; }
QFrame#header { background: #172421; border-bottom: 1px solid #31443e; }
QFrame#dialogBar { background: transparent; }
QDialog { border: 1px solid #3b554d; }
QFrame#rail, QFrame#inspector { background: #17221f; border: 1px solid #2d403a; border-radius: 9px; }
QFrame#canvasShell { background: #101715; border: 1px solid #2d403a; border-radius: 9px; }
QFrame#canvasBar { background: #1b2a26; border-bottom: 1px solid #344944; }
QFrame#canvasFooter { background: #182523; border-top: 1px solid #344944; }
QFrame#metric { background: #20312c; border: 1px solid #344d45; border-radius: 7px; }
QFrame#scaleCard { background: #1b2b27; border: 1px solid #354e46; border-radius: 7px; }
QFrame#rule { background: #354741; min-height: 1px; max-height: 1px; }
QLabel#brand { color: #f2fbf7; font-family: "Segoe UI"; font-size: 21px; font-weight: 700; }
QLabel#document { color: #a2bcb2; font-size: 12px; }
QLabel#welcome { color: #c5d8d1; font-size: 13px; }
QPushButton#question { text-align: left; color: #b7e7d6; font-size: 13px; padding: 6px 9px;
  border: 1px solid #304840; background: #1c302a; }
QPushButton#question:hover { background: #2d5145; }
QLabel#instruction { color: #d6e8e1; font-size: 14px; }
QLabel#stepNumber { background: #29493e; color: #99dfc5; font-size: 13px; border-radius: 11px; }
QLabel#guideNote { background: #233831; color: #abe7d1; border-radius: 6px; padding: 10px; font-size: 13px; }
QLabel#section { color: #f2faf6; font-size: 16px; font-weight: 700; }
QLabel#smallTitle, QGroupBox { color: #b9cec6; font-size: 11px; font-weight: 700; }
QLabel#subtle, QLabel#statusBarText { color: #97b0a8; font-size: 11px; }
QLabel#fileTitle { color: #eef8f3; font-size: 13px; font-weight: 700; }
QLabel#metricValue { color: #b6f0d9; font: 700 22px "Segoe UI"; }
QLabel#metricLabel { color: #b2c7be; font-size: 11px; }
QLabel#attention { color: #ecd19a; font-size: 11px; }
QPushButton, QToolButton { background: #223531; color: #e3f0eb; border: 1px solid #3a554d;
  border-radius: 6px; min-height: 25px; padding: 4px 11px; }
QPushButton:hover, QToolButton:hover { background: #304941; border-color: #577669; }
QPushButton:pressed, QToolButton:pressed, QPushButton:checked { background: #2c5147; border-color: #6ab3a0; }
QPushButton:disabled, QToolButton:disabled { background: #1c2a27; color: #70867f; border-color: #31413d; }
QPushButton#primary { background: #99dfc5; color: #142620; border-color: #99dfc5; font-weight: 700; }
QPushButton#primary:hover { background: #b5efd9; }
QPushButton#primary:disabled { background: #30443d; border-color: #40564e; color: #98b0a6; }
QPushButton#tool { text-align: left; padding-left: 10px; background: transparent; border-color: transparent; }
QPushButton#tool:hover { background: #273c35; border-color: #3d5d52; }
QPushButton#tool:checked { background: #2d4b41; border-color: #608e7e; color: #c3f7e3; font-weight: 700; }
QPushButton#tool:disabled { color: #728b80; }
QPushButton#guideLink { color: #9fd9c4; font-size: 12px; background: #1b302a; border: 1px solid #375349;
    border-radius: 5px; min-height: 20px; padding: 1px 7px; }
QPushButton#guideLink:hover { background: #335447; border-color: #76b89f; color: #defaec; }
QPushButton#guideToggle { min-height: 22px; padding: 3px 10px; }
QToolButton#moreTools { padding-right: 18px; }
QComboBox#mineralPicker QLineEdit { border: none; background: transparent; padding: 0; }
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPlainTextEdit {
  background: #101b18; color: #e4f0e8; selection-background-color: #426b5e;
  border: 1px solid #3c554d; border-radius: 5px; padding: 5px 8px; min-height: 21px; }
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color: #8bccb6; }
QComboBox QAbstractItemView { background: #172621; selection-background-color: #36564b; }
QCheckBox { color: #a9bfb6; spacing: 7px; }
QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid #5e8375; border-radius: 3px; background: #172721; }
QCheckBox::indicator:checked { background: #91d5bf; border: 1px solid #abecd6; }
QLabel#detail { background: #10201c; border: 1px solid #36594e; border-radius: 6px;
  padding: 9px; color: #b8efda; font-size: 12px; }
QScrollArea, QScrollArea > QWidget > QWidget { background: #111918; border: none; }
QScrollArea#inspectorScroll, QFrame#overview { background: #17221f; }
QTabWidget::pane { border: 1px solid #38534a; border-radius: 6px; background: #15231f; }
QTabBar::tab { background: #1b3029; color: #adc9bf; border-bottom: 2px solid #28453b;
  min-height: 25px; padding: 5px 12px; }
QTabBar::tab:selected { background: #28463d; border-bottom: 2px solid #99dfc5; color: #edfff6; }
QListWidget { background: #13201c; border: 1px solid #334f43; border-radius: 5px; }
QListWidget::item { padding: 6px 2px; }
QListWidget::item:selected { background: #2d4940; }
QListWidget#lessons::item { padding: 11px 6px; font-size: 13px; border-left: 3px solid transparent; }
QListWidget#lessons::item:selected { background: #27493f; color: #b8f4de; border-left: 3px solid #94dfc5; }
QTableView { background: #182622; alternate-background-color: #1d2d28; border: 1px solid #355148;
  border-radius: 5px; gridline-color: #314842; outline: 0; }
QTableView::item { padding: 3px 5px; }
QTableView::item:selected { background: #36594e; color: #f1fff8; }
QScrollBar:horizontal { background: #172320; height: 13px; margin: 0; }
QScrollBar::handle:horizontal { background: #49675d; min-width: 24px; border-radius: 4px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QHeaderView::section { background: #22352f; color: #bcd6ca; padding: 6px; border: 0; border-bottom: 1px solid #3d5b51; }
QScrollBar:vertical { background: #172320; width: 9px; margin: 0; }
QScrollBar::handle:vertical { background: #49675d; min-height: 20px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #111918; width: 7px; }
QToolTip { background: #203831; color: #e5f2ed; border: 1px solid #587b6e; padding: 5px; }
"""
