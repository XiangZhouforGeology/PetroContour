"""Desktop palettes. Image pixels and exported scientific class colours stay constant."""

from pathlib import Path
from string import Template

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor


DEFAULT = "porcelain"
_FIELDS = "name bg panel field ink muted border edge soft hover accent action pressed on_action warning track".split()
THEMES = {
    key: dict(zip(_FIELDS, values.split(), strict=True)) for key, values in {
        "porcelain": ("岩白蓝 #edf1f7 #ffffff #f7f9fc #182743 #556580 #dbe2ed #bbc8da "
                      "#eaf1ff #dee9ff #214fc4 #275cd7 #1946b4 #ffffff #a04b14 #b3bfd1"),
        "slate": ("深空蓝 #111520 #1b2130 #151b28 #eef2ff #a9b7cf #303c52 #44516b "
                  "#253656 #31456a #93baff #94baff #b1cfff #111c36 #ffba74 #536482"),
        "sand": ("砂岩棕 #f2ede7 #fffdf9 #faf6f0 #382b24 #766156 #e6d9cd #cfb9a7 "
                 "#f8e9dc #f4ddca #93401b #a14720 #833212 #ffffff #875218 #cbb5a3"),
        "iris": ("暮光紫 #201e2e #2b283e #242136 #f7f2ff #c2b9d7 #413c56 #5e5578 "
                 "#41365e #504573 #d4baff #c7a8ff #dfcbff #231434 #ffc783 #6d6289"),
    }.items()
}


def preferences():
    return QSettings("PetroContour", "PetroContour")


def remember_theme(key):
    preferences().setValue("appearance/theme", key)


def current_theme():
    key = preferences().value("appearance/theme", DEFAULT, type=str)
    return key if key in THEMES else DEFAULT


def tone(widget, role):
    owner = widget.window()
    while owner is not None and not hasattr(owner, "theme_key"):
        owner = owner.parentWidget()
    return QColor(THEMES[getattr(owner, "theme_key", DEFAULT)][role])


def stylesheet(key):
    assets = Path(__file__).resolve().with_name("assets")
    return _STYLE.substitute(THEMES[key], assets=assets.as_posix())


# A family list on every widget triggers a costly font scan on Windows.
# Let Qt resolve missing glyphs and style the Latin headings separately.
_STYLE = Template("""
* { font-family: "Microsoft YaHei UI"; color: $ink; font-size: 12px; }
QMainWindow { background: transparent; }
QWidget#workspace, QDialog { background: $bg; }
QWidget#workspace[roundedWindow="true"] { border-radius: 14px; }
QFrame#header[roundedWindow="true"] { border-top-left-radius: 14px; border-top-right-radius: 14px; }
QMenu { background: $panel; border: 1px solid $edge; padding: 5px; }
QMenu::item { padding: 7px 24px; border-radius: 4px; }
QMenu::item:selected { background: $soft; color: $accent; }
QMenu::item:disabled { color: $muted; }
QMenu::separator { height: 1px; background: $border; margin: 4px 5px; }
QFrame#header { background: $panel; border-bottom: 1px solid $border; }
QFrame#dialogBar { background: transparent; }
QDialog { border: 1px solid $edge; }
SurfaceDialog { background: transparent; border: none; }
QFrame#rail, QFrame#inspector, QFrame#canvasShell {
  background: $panel; border: 1px solid $border; border-radius: 10px; }
QFrame#canvasBar { background: $panel; border-bottom: 1px solid $border;
  border-top-left-radius: 9px; border-top-right-radius: 9px; }
QFrame#canvasFooter { background: $panel; border-top: 1px solid $border;
  border-bottom-left-radius: 9px; border-bottom-right-radius: 9px; }
QFrame#metric, QFrame#scaleCard { background: $field; border: 1px solid $border; border-radius: 7px; }
QFrame#rule { background: $border; min-height: 1px; max-height: 1px; margin: 3px 0; }
QLabel#brand { font-family: "Segoe UI"; font-size: 20px; font-weight: 700; }
QLabel#document { color: $muted; }
QLabel#welcome { font-size: 13px; }
QLabel#helpSubtitle { color: $accent; font-size: 13px; padding: 2px 0; font-weight: 600; }
QLabel#instruction { font-size: 14px; }
QLabel#stepNumber { background: $hover; color: $accent; font-size: 13px; border-radius: 11px; }
QLabel#guideNote { background: $soft; color: $accent; border-radius: 6px; padding: 10px; font-size: 13px; }
QLabel#section { font-size: 15px; font-weight: 700; }
QLabel#smallTitle, QGroupBox { color: $muted; font-size: 12px; font-weight: 700; }
QLabel#subtle, QLabel#statusBarText { color: $muted; font-size: 11px; }
QLabel#fileTitle { font-size: 13px; font-weight: 700; }
QLabel#metricValue { color: $accent; font: 700 22px "Segoe UI"; }
QLabel#metricLabel { color: $muted; font-size: 11px; }
QLabel#attention { color: $warning; font-size: 11px; }
QPushButton, QToolButton#moreTools, QToolButton#themes {
  background: $panel; color: $ink; border: 1px solid $edge; border-radius: 6px;
  min-height: 24px; padding: 4px 10px; }
QPushButton:hover, QToolButton#moreTools:hover, QToolButton#themes:hover { background: $soft; border-color: $accent; }
QPushButton:focus, QToolButton#moreTools:focus, QToolButton#themes:focus { border-color: $accent; }
QPushButton:pressed, QPushButton:checked { background: $hover; color: $accent; border-color: $accent; }
QPushButton:disabled, QToolButton#moreTools:disabled { background: $field; color: $muted; border-color: $border; }
QPushButton#primary { background: $action; color: $on_action; border-color: $action; font-weight: 700; }
QPushButton#primary:hover, QPushButton#primary:focus { background: $pressed; border-color: $pressed; }
QPushButton#primary:disabled { background: $field; border-color: $border; color: $muted; }
QPushButton#tool { text-align: left; padding-left: 10px; background: $field; border-color: $border; }
QPushButton#tool:hover { background: $soft; border-color: $accent; }
QPushButton#tool:checked { background: $soft; border-color: $accent; color: $accent; font-weight: 700; }
QPushButton#vectorLink, QPushButton#guideLink { color: $accent; font-size: 12px; background: $soft; border: 1px solid $soft;
    border-radius: 5px; min-height: 20px; padding: 1px 7px; }
QPushButton#vectorLink:hover, QPushButton#guideLink:hover, QPushButton#question:hover { background: $hover; border-color: $accent; }
QPushButton#question { text-align: left; color: $accent; font-size: 13px; padding: 6px 9px;
  border: 1px solid $border; background: $field; }
QPushButton#credit { color: $muted; font-size: 11px; padding: 1px; border: none; background: transparent; min-height: 16px; }
QPushButton#credit:hover { color: $accent; }
QPushButton#guideToggle { min-height: 22px; padding: 3px 10px; }
QToolButton#moreTools, QToolButton#themes { padding-right: 19px; }
QToolButton#moreTools::menu-indicator, QToolButton#themes::menu-indicator { subcontrol-position: center right; right: 5px; }
QFrame#layers { background: $field; border: 1px solid $border; border-radius: 7px; }
QPushButton#layer { background: transparent; border: none; min-height: 22px; padding: 3px 3px; border-radius: 5px; }
QPushButton#layer:hover { background: $hover; }
QPushButton#layer:checked { background: $action; color: $on_action; font-weight: 700; }
QPushButton#layer:disabled { color: $muted; background: transparent; }
QPushButton#zoom { min-height: 24px; padding: 4px 1px; border-color: $border; }
QLabel#zoomValue { color: $muted; font-size: 11px; }
QPushButton#pan { min-height: 24px; padding: 4px 2px; }
QPushButton#pan:checked { color: $accent; background: $soft; border-color: $accent; }
QFrame#areaBar { background: $panel; border-top: 1px solid $border; border-bottom: 1px solid $border; }
QFrame#areaBar QPushButton, QFrame#areaBar QComboBox { min-height: 21px; padding: 3px 6px; font-size: 12px; }
QFrame#areaBar QPushButton::menu-indicator { width: 0; }
QFrame#areaBar QPushButton:checked { color: $on_action; background: $action; border-color: $action; }
QProgressBar#areaProgress { min-height: 21px; max-height: 23px; text-align: center; font-size: 12px;
                          color: $ink; border: 1px solid $border; background: $field; border-radius: 5px; }
QProgressBar#areaProgress::chunk { background: $hover; border-radius: 4px; }
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPlainTextEdit {
  background: $field; color: $ink; selection-background-color: $action; selection-color: $on_action;
  border: 1px solid $edge; border-radius: 5px; padding: 5px 8px; min-height: 21px; }
QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled { color: $muted; border-color: $border; }
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus { border-color: $accent; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
  width: 18px; border: none; background: transparent; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
QDoubleSpinBox::down-button:hover { background: $hover; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("$assets/up.svg"); width: 10px; height: 7px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("$assets/chevron.svg"); width: 10px; height: 7px; }
QPushButton[inlineHelp="true"] { padding-left: 28px; padding-right: 28px; }
QComboBox[optionHelp="true"] { combobox-popup: 0; }
QComboBox::drop-down { width: 18px; border: none; background: transparent; }
QComboBox[optionHelp="true"]::drop-down { width: 24px; }
QComboBox::down-arrow { image: url("$assets/chevron.svg"); width: 12px; height: 8px; }
QComboBox#mineralPicker QLineEdit { border: none; background: transparent; padding: 0; min-height: 0; }
QComboBox QAbstractItemView, QCompleter QAbstractItemView {
  background: $panel; color: $ink; selection-background-color: $action; selection-color: $on_action; }
QCheckBox { color: $ink; spacing: 7px; }
QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid $edge; border-radius: 3px; background: $field; }
QCheckBox::indicator:checked { image: url("$assets/checked.svg"); background: $action; border: 1px solid $action; }
QCheckBox::indicator:hover { border-color: $accent; }
QLabel#detail { background: $soft; border: 1px solid $border; border-radius: 6px;
  padding: 9px; color: $ink; font-size: 12px; }
QScrollArea, QScrollArea > QWidget > QWidget { background: $bg; border: none; }
QScrollArea#inspectorScroll, QFrame#overview { background: $panel; }
QProgressBar { text-align: center; color: $ink; background: $field; border: 1px solid $edge;
  min-height: 18px; border-radius: 4px; }
QProgressBar::chunk { background: $hover; border-radius: 3px; }
QTabWidget::pane { border: 1px solid $border; border-radius: 6px; background: $panel; }
QTabBar::tab { background: $field; color: $muted; border-bottom: 2px solid $border;
  min-height: 25px; padding: 5px 12px; }
QTabBar::tab:selected { background: $soft; border-bottom: 2px solid $accent; color: $accent; }
QListWidget { background: $panel; border: 1px solid $border; border-radius: 5px; }
QListWidget::item { padding: 6px 2px; }
QListWidget::item:selected { background: $soft; color: $accent; }
QListWidget#lessons::item { padding: 11px 6px; font-size: 13px; border-left: 3px solid transparent; }
QListWidget#lessons::item:selected { background: $soft; color: $accent; border-left: 3px solid $accent; }
QTableView { background: $panel; alternate-background-color: $field; border: 1px solid $border;
  border-radius: 5px; gridline-color: $border; outline: 0; }
QTableView::item { padding: 3px 5px; }
QTableView::item:selected { background: $hover; color: $accent; font-weight: 700; }
QScrollBar:horizontal { background: $field; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background: $track; min-width: 24px; border-radius: 4px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QHeaderView::section { background: $field; color: $muted; padding: 6px; border: 0; border-bottom: 1px solid $border; }
QScrollBar:vertical { background: $field; width: 9px; margin: 0; }
QScrollBar::handle:vertical { background: $track; min-height: 20px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: $bg; }
QToolTip { background: $panel; color: $ink; border: 1px solid $edge; padding: 5px; }
""")
