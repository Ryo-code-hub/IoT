"""Unified visual tokens for the three PySide6 front-ends (publisher / subscriber / analysis).

Member 4 owns this file. Every GUI should call ``apply_theme(app)`` once at start-up and
``apply_matplotlib_theme()`` before the first figure so that colours, fonts and chart styles
match across the three ends.

    from common.theme import apply_theme, apply_matplotlib_theme
    app = QApplication(sys.argv)
    apply_theme(app)
    apply_matplotlib_theme()
"""

from __future__ import annotations

# --- palette ---------------------------------------------------------------
BG = "#F4F6F9"          # window background
PANEL = "#FFFFFF"       # cards, chart canvas background
INK = "#1B2733"         # primary text
MUTED = "#5C6B7A"       # secondary text
BORDER = "#D5DDE6"      # separators, table grid
ACCENT = "#1F6FEB"      # primary action / selection
ACCENT_DARK = "#1552B8"
WARN = "#E8590C"        # forecast / warning
OK = "#2B8A3E"
DANGER = "#C92A2A"

# --- metric colours (identical in all three GUIs and all charts) -----------
METRIC_COLORS = {
    "temperature": "#D9480F",
    "humidity": "#1C7ED6",
    "pressure": "#2B8A3E",
}

FONT_FAMILY = "Microsoft YaHei UI"
FONT_SIZE = 10
CHART_DPI = 100

# Chart grid / spine styling shared by every matplotlib figure.
CHART = {
    "figure.facecolor": PANEL,
    "axes.facecolor": PANEL,
    "axes.edgecolor": BORDER,
    "axes.labelcolor": INK,
    "axes.titlecolor": INK,
    "axes.titlesize": 11,
    "axes.labelsize": 10,
    "axes.grid": True,
    "grid.color": "#E6EBF1",
    "grid.linewidth": 0.8,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "legend.frameon": False,
    "legend.fontsize": 9,
    "font.size": 10,
    "lines.linewidth": 1.6,
}

QSS = f"""
QWidget {{
    background: {BG};
    color: {INK};
    font-family: "{FONT_FAMILY}";
    font-size: {FONT_SIZE}pt;
}}
QGroupBox {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 6px;
    margin-top: 10px;
    padding: 10px 8px 8px 8px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: {MUTED};
}}
QPushButton {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 5px;
    padding: 5px 12px;
    min-height: 18px;
}}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT}; }}
QPushButton:disabled {{ color: #A6B1BC; }}
QPushButton#primary {{
    background: {ACCENT};
    border-color: {ACCENT};
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton#primary:hover {{ background: {ACCENT_DARK}; border-color: {ACCENT_DARK}; }}
QLineEdit, QComboBox, QDateTimeEdit, QSpinBox, QDoubleSpinBox {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 4px;
    padding: 4px 6px;
    selection-background-color: {ACCENT};
}}
QComboBox QAbstractItemView {{
    background: {PANEL};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QTabWidget::pane {{
    background: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 6px;
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {MUTED};
    padding: 7px 18px;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{
    color: {ACCENT};
    border-bottom: 2px solid {ACCENT};
    font-weight: 600;
}}
QTableWidget {{
    background: {PANEL};
    gridline-color: {BORDER};
    border: 1px solid {BORDER};
    border-radius: 6px;
    selection-background-color: #E7F0FF;
    selection-color: {INK};
}}
QHeaderView::section {{
    background: #EDF1F6;
    color: {MUTED};
    border: none;
    border-right: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER};
    padding: 5px 8px;
    font-weight: 600;
}}
QStatusBar {{ color: {MUTED}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #C7D1DC; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
"""


def apply_theme(app) -> None:
    """Apply the shared Qt stylesheet to a QApplication."""
    app.setStyleSheet(QSS)


def apply_matplotlib_theme() -> None:
    """Apply the shared matplotlib style; safe to call repeatedly."""
    import matplotlib

    matplotlib.rcParams.update(CHART)
    matplotlib.rcParams["font.sans-serif"] = [
        "Microsoft YaHei", "SimHei", "DejaVu Sans",
    ]
    matplotlib.rcParams["axes.unicode_minus"] = False
