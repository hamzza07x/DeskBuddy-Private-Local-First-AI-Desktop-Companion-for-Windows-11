"""Visual design tokens and the global Qt stylesheet (dark liquid glass)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

# Palette ---------------------------------------------------------------------
BG_DEEP = "#060a14"
BG_NAVY = "#0a1122"
PANEL = "rgba(255,255,255,0.045)"
PANEL_STRONG = "rgba(255,255,255,0.075)"
BORDER = "rgba(255,255,255,0.10)"
BORDER_STRONG = "rgba(255,255,255,0.17)"
TEXT = "#eef2ff"
TEXT_SOFT = "#d5dcf2"
MUTED = "#96a4c4"
FAINT = "#6f7fa3"
MINT = "#8be9d0"
LILAC = "#b9a7ff"
PEACH = "#ffc5a8"
PINK = "#ff9cc8"
GOLD = "#ffd166"
DANGER = "#ff7a90"
SKY = "#7dd3fc"

CATEGORY_COLORS: dict[str, str] = {
    "Programming": "#8be9d0",
    "Software Development": "#6ee7b7",
    "Computer Science Learning": "#7dd3fc",
    "Research": "#b9a7ff",
    "Reading": "#a5b4fc",
    "Writing": "#ffc5a8",
    "University Work": "#93c5fd",
    "Project Development": "#c4b5fd",
    "Design": "#ff9cc8",
    "Content Creation": "#f9a8d4",
    "Communication": "#ffd166",
    "Administration": "#fdba74",
    "Entertainment": "#fca5a5",
    "Social Media": "#f0abfc",
    "General Browsing": "#94a3b8",
    "Idle or Uncertain": "#64748b",
}

CLASSIFICATION_COLORS: dict[str, str] = {
    "productive": "#8be9d0",
    "neutral": "#93c5fd",
    "distracting": "#ffc5a8",
    "uncertain": "#64748b",
}

FALLBACK_COLORS = ["#8be9d0", "#b9a7ff", "#ffc5a8", "#ff9cc8", "#ffd166", "#7dd3fc", "#a3e635", "#fca5a5"]


def category_color(name: str) -> str:
    if name in CATEGORY_COLORS:
        return CATEGORY_COLORS[name]
    return FALLBACK_COLORS[sum(ord(ch) for ch in name) % len(FALLBACK_COLORS)]


def classification_color(name: str) -> str:
    return CLASSIFICATION_COLORS.get(name.lower(), "#64748b")


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG_DEEP))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor("#0d1528"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#111b31"))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor("#131e36"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#2a5f5a"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#101a2f"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    app.setPalette(palette)
    app.setStyleSheet(APP_STYLESHEET)


APP_STYLESHEET = f"""
* {{
    color: {TEXT};
    font-family: "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif;
    font-size: 13px;
    outline: none;
}}
QMainWindow, QDialog {{ background: {BG_DEEP}; }}
QWidget#liquidRoot, QWidget#pageCanvas, QScrollArea#pageScroll, QScrollArea#pageScroll > QWidget > QWidget {{
    background: transparent;
}}
QLabel {{ background: transparent; }}
QLabel#pageTitle {{ font-family: "Segoe UI Variable Display", "Segoe UI", sans-serif; font-size: 30px; font-weight: 750; color: #f6f8ff; letter-spacing: -0.5px; }}
QLabel#pageSubtitle {{ font-size: 13.5px; color: {MUTED}; }}
QLabel#sectionTitle {{ font-family: "Segoe UI Variable Display", "Segoe UI", sans-serif; font-size: 16.5px; font-weight: 680; color: #f1f5ff; }}
QLabel#cardTitle {{ font-size: 14px; font-weight: 680; color: #eef2ff; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#faint {{ color: {FAINT}; font-size: 12px; }}
QLabel#statValue {{ font-family: "Segoe UI Variable Display", "Segoe UI", sans-serif; font-size: 27px; font-weight: 750; color: #f7f9ff; letter-spacing: -0.4px; }}
QLabel#statLabel {{ font-size: 11.5px; font-weight: 650; color: {MUTED}; letter-spacing: 0.06em; }}
QLabel#bigNumber {{ font-family: "Segoe UI Variable Display", "Segoe UI", sans-serif; font-size: 22px; font-weight: 720; }}
QLabel#toast {{ background: rgba(12,22,40,0.96); border: 1px solid rgba(139,233,208,0.35); border-radius: 12px; padding: 10px 16px; color: #e9fff9; font-weight: 600; }}
QLabel#toastWarn {{ background: rgba(32,22,12,0.96); border: 1px solid rgba(255,209,102,0.45); border-radius: 12px; padding: 10px 16px; color: #ffe9b8; font-weight: 600; }}
QLabel#toastError {{ background: rgba(36,14,22,0.96); border: 1px solid rgba(255,122,144,0.45); border-radius: 12px; padding: 10px 16px; color: #ffd7de; font-weight: 600; }}
QLabel#fieldLabel {{ color: {MUTED}; font-size: 12.5px; font-weight: 600; }}
QLabel#hintLabel {{ color: {FAINT}; font-size: 12px; }}
QLabel#bannerTitle {{ font-weight: 700; font-size: 14px; }}
QLabel#pill {{
    border-radius: 11px; padding: 3px 10px; font-size: 11.5px; font-weight: 700;
    background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10); color: #dbe4fb;
}}
QLabel#emptyTitle {{ font-size: 16px; font-weight: 680; color: #e8edff; }}
QLabel#emptyBody {{ color: {MUTED}; font-size: 13px; }}

QFrame#glassCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(255,255,255,0.065), stop:1 rgba(255,255,255,0.032));
    border: 1px solid {BORDER};
    border-radius: 20px;
}}
QFrame#glassCardSubtle {{
    background: rgba(255,255,255,0.035);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 15px;
}}
QFrame#sidebar {{
    background: rgba(9,15,30,0.82);
    border-right: 1px solid rgba(255,255,255,0.08);
}}
QFrame#topBar {{ background: transparent; }}
QFrame#inlineBox {{
    background: rgba(255,255,255,0.035); border: 1px solid rgba(255,255,255,0.08); border-radius: 13px;
}}
QFrame#banner {{
    background: rgba(139,233,208,0.075); border: 1px solid rgba(139,233,208,0.28); border-radius: 16px;
}}
QFrame#bannerWarn {{
    background: rgba(255,209,102,0.075); border: 1px solid rgba(255,209,102,0.32); border-radius: 16px;
}}
QFrame#bannerDanger {{
    background: rgba(255,122,144,0.08); border: 1px solid rgba(255,122,144,0.32); border-radius: 16px;
}}
QFrame#bannerLilac {{
    background: rgba(185,167,255,0.075); border: 1px solid rgba(185,167,255,0.30); border-radius: 16px;
}}
QFrame#sessionCard {{
    background: rgba(255,255,255,0.038); border: 1px solid rgba(255,255,255,0.085); border-radius: 16px;
}}
QFrame#recCard {{
    background: rgba(255,255,255,0.038); border: 1px solid rgba(255,255,255,0.085); border-radius: 15px;
}}
QFrame#divider {{ background: rgba(255,255,255,0.08); max-height: 1px; min-height: 1px; border: none; }}

QPushButton {{
    background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12);
    border-radius: 11px; padding: 8px 14px; color: #eaf0ff; font-weight: 600;
}}
QPushButton:hover {{ background: rgba(255,255,255,0.11); border-color: rgba(255,255,255,0.22); }}
QPushButton:pressed {{ background: rgba(255,255,255,0.04); }}
QPushButton:disabled {{ color: #5e6c8b; background: rgba(255,255,255,0.025); border-color: rgba(255,255,255,0.05); }}
QPushButton#primaryButton {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {MINT}, stop:0.55 #a8d8f5, stop:1 {LILAC});
    color: #071120; border: none; font-weight: 750; padding: 9px 16px;
}}
QPushButton#primaryButton:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #a6f6e3, stop:0.55 #bde4fb, stop:1 #cbbdff); }}
QPushButton#primaryButton:disabled {{ background: rgba(255,255,255,0.08); color: #5e6c8b; }}
QPushButton#softButton {{
    background: rgba(139,233,208,0.11); border: 1px solid rgba(139,233,208,0.28); color: #bff5e9;
}}
QPushButton#softButton:hover {{ background: rgba(139,233,208,0.19); }}
QPushButton#lilacButton {{
    background: rgba(185,167,255,0.12); border: 1px solid rgba(185,167,255,0.30); color: #ded5ff;
}}
QPushButton#lilacButton:hover {{ background: rgba(185,167,255,0.20); }}
QPushButton#dangerButton {{
    background: rgba(255,122,144,0.10); border: 1px solid rgba(255,122,144,0.32); color: #ffc7d1;
}}
QPushButton#dangerButton:hover {{ background: rgba(255,122,144,0.20); }}
QPushButton#ghostButton {{ background: transparent; border: 1px solid rgba(255,255,255,0.11); color: #c4cfec; }}
QPushButton#ghostButton:hover {{ background: rgba(255,255,255,0.06); }}
QPushButton#linkButton {{ background: transparent; border: none; color: {MINT}; padding: 4px 2px; font-weight: 650; }}
QPushButton#linkButton:hover {{ color: #c6fff2; }}
QPushButton#navButton {{
    text-align: left; padding: 11px 14px; border-radius: 12px; background: transparent;
    border: 1px solid transparent; color: #9eabd0; font-weight: 620; font-size: 13.5px;
}}
QPushButton#navButton:hover {{ background: rgba(255,255,255,0.05); color: #eef3ff; }}
QPushButton#navButton:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(139,233,208,0.17), stop:1 rgba(185,167,255,0.08));
    color: #a9f4e5; border: 1px solid rgba(139,233,208,0.30);
}}
QPushButton#dayChip {{
    padding: 5px 11px; border-radius: 10px; font-size: 12px; font-weight: 650;
    background: rgba(255,255,255,0.04); color: {MUTED}; border: 1px solid rgba(255,255,255,0.09);
}}
QPushButton#dayChip:checked {{ background: rgba(139,233,208,0.16); color: #a9f4e5; border-color: rgba(139,233,208,0.4); }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTimeEdit, QDateEdit, QPlainTextEdit, QTextEdit {{
    background: rgba(6,11,23,0.72); border: 1px solid rgba(255,255,255,0.12);
    border-radius: 10px; padding: 8px 10px; color: #eef2ff; selection-background-color: #2a6b63;
    selection-color: #ffffff;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QTimeEdit:focus, QDateEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid rgba(139,233,208,0.65); background: rgba(8,15,29,0.88);
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled, QPlainTextEdit:disabled {{
    color: #64718f; background: rgba(255,255,255,0.02); border-color: rgba(255,255,255,0.05);
}}
QLineEdit::placeholder {{ color: #5e6c8b; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QTimeEdit::up-button, QDateEdit::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button, QTimeEdit::down-button, QDateEdit::down-button {{
    width: 16px; border: none; background: rgba(255,255,255,0.04); border-radius: 4px; margin: 1px;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow, QTimeEdit::up-arrow, QDateEdit::up-arrow {{
    image: none; width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid #9fb0d3;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QTimeEdit::down-arrow, QDateEdit::down-arrow {{
    image: none; width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid #9fb0d3;
}}
QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow, QDateEdit::down-arrow {{
    image: none; width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid #9fb0d3; margin-right: 7px;
}}
QComboBox QAbstractItemView {{
    background: #111b31; border: 1px solid rgba(255,255,255,0.16); border-radius: 8px;
    selection-background-color: rgba(139,233,208,0.18); selection-color: #eafffa; padding: 4px; outline: none;
}}
QCheckBox, QRadioButton {{ spacing: 8px; color: #dbe3f7; }}
QCheckBox::indicator {{
    width: 17px; height: 17px; border-radius: 5px; border: 1px solid rgba(255,255,255,0.25); background: rgba(6,11,23,0.7);
}}
QCheckBox::indicator:hover {{ border-color: rgba(139,233,208,0.65); }}
QCheckBox::indicator:checked {{ background: {MINT}; border: 3px solid #173c39; }}
QCheckBox:disabled {{ color: #64718f; }}
QRadioButton::indicator {{
    width: 16px; height: 16px; border-radius: 9px; border: 1px solid rgba(255,255,255,0.25); background: rgba(6,11,23,0.7);
}}
QRadioButton::indicator:checked {{ background: {MINT}; border: 4px solid #173c39; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px 4px 2px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.16); border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,0.28); }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: rgba(255,255,255,0.16); border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QListWidget, QTextBrowser, QPlainTextEdit#emailPreview {{
    background: rgba(6,11,23,0.62); border: 1px solid rgba(255,255,255,0.10); border-radius: 13px; padding: 6px;
}}
QListWidget::item {{ border-radius: 10px; padding: 8px 10px; margin: 2px 0; }}
QListWidget::item:selected {{ background: rgba(139,233,208,0.14); color: #eafffa; }}
QListWidget::item:hover {{ background: rgba(255,255,255,0.05); }}
QTextBrowser {{ padding: 10px; color: #dbe4fb; }}
QProgressBar {{
    border: 1px solid rgba(255,255,255,0.12); border-radius: 8px; background: rgba(6,11,23,0.65);
    height: 16px; text-align: center; color: #dffaf4; font-size: 11.5px; font-weight: 650;
}}
QProgressBar::chunk {{
    border-radius: 7px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {MINT}, stop:1 {LILAC});
}}
QToolTip {{ background: #111b31; color: #eef2ff; border: 1px solid rgba(255,255,255,0.18); padding: 5px 8px; border-radius: 6px; }}
QMenu {{ background: #111a2e; border: 1px solid rgba(255,255,255,0.14); padding: 6px; border-radius: 10px; }}
QMenu::item {{ padding: 7px 22px 7px 14px; border-radius: 6px; }}
QMenu::item:selected {{ background: rgba(139,233,208,0.16); color: {MINT}; }}
QMenu::separator {{ height: 1px; background: rgba(255,255,255,0.10); margin: 5px 8px; }}
QMessageBox {{ background: #0d162b; }}
QMessageBox QLabel {{ color: #e7edff; font-size: 13.5px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{
    background: rgba(255,255,255,0.04); color: {MUTED}; padding: 8px 16px; border-radius: 10px; margin-right: 6px; font-weight: 620;
}}
QTabBar::tab:selected {{ background: rgba(139,233,208,0.15); color: #a9f4e5; border: 1px solid rgba(139,233,208,0.3); }}
QTabBar::tab:hover {{ color: #eef3ff; }}
"""
