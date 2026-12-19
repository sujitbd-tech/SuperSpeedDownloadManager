"""Dark theme + app icon (drawn in code, no image files needed)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

BG = "#0f131a"
PANEL = "#171c26"
PANEL2 = "#1e2432"
BORDER = "#2a3142"
TEXT = "#e6e9ef"
MUTED = "#8b94a7"
ACCENT = "#2f8cff"
ACCENT2 = "#19d3ff"
GOLD = "#ffc233"
GREEN = "#2ecc71"
RED = "#ff5c6c"

QSS = f"""
* {{ font-family: "Segoe UI", "Nirmala UI", sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; }}
QToolBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER}; spacing: 4px; padding: 6px 8px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 7px 12px; }}
QToolButton:hover {{ background: {PANEL2}; border-color: {BORDER}; }}
QToolButton:pressed {{ background: {ACCENT}; }}
QListWidget {{ background: {PANEL}; border: none; border-right: 1px solid {BORDER}; padding: 6px; outline: 0; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 8px; margin: 1px 0; }}
QListWidget::item:hover {{ background: {PANEL2}; }}
QListWidget::item:selected {{ background: {ACCENT}; color: white; }}
QTableView {{ background: {BG}; alternate-background-color: #121720; border: none; gridline-color: transparent;
             selection-background-color: #23406b; selection-color: white; outline: 0; }}
QTableView::item {{ padding: 4px 6px; border: none; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
                       padding: 7px 8px; font-weight: 600; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {MUTED}; padding: 0 8px; }}
QPushButton {{ background: {PANEL2}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 16px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {MUTED}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: #4a9dff; }}
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox, QTimeEdit, QTextEdit {{
    background: {PANEL}; border: 1px solid {BORDER}; border-radius: 7px; padding: 6px 8px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL}; selection-background-color: {ACCENT}; border: 1px solid {BORDER}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; top: -1px; }}
QTabBar::tab {{ background: transparent; padding: 8px 16px; color: {MUTED}; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 8px; border: 2px solid {MUTED}; background: transparent; }}
QRadioButton::indicator:checked {{ border-color: {ACCENT}; background: qradialgradient(cx:.5, cy:.5, radius:.5, fx:.5, fy:.5, stop:0 {ACCENT}, stop:.55 {ACCENT}, stop:.6 transparent); }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 2px solid {MUTED}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 6px; border-radius: 8px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 4px; }}
QScrollBar:vertical {{ background: transparent; width: 11px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 5px; min-width: 30px; }}
QToolTip {{ background: {PANEL2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 5px; }}
QLabel#hint {{ color: {MUTED}; }}
QLabel#title {{ font-size: 15px; font-weight: 600; }}
"""


def make_app_icon(size: int = 256) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92)
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, QColor("#1f6bff"))
    g.setColorAt(1, QColor("#19d3ff"))
    p.setBrush(QBrush(g))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(r, size * 0.22, size * 0.22)
    # lightning bolt
    s = size
    bolt = QPainterPath()
    pts = [(0.56, 0.12), (0.30, 0.54), (0.46, 0.54), (0.40, 0.88), (0.72, 0.42), (0.54, 0.42), (0.62, 0.12)]
    bolt.moveTo(QPointF(pts[0][0] * s, pts[0][1] * s))
    for x, y in pts[1:]:
        bolt.lineTo(QPointF(x * s, y * s))
    bolt.closeSubpath()
    p.setBrush(QColor("#ffd84d"))
    p.setPen(QPen(QColor("#b8860b"), s * 0.012))
    p.drawPath(bolt)
    p.end()
    return QIcon(pm)


def save_icon_files(out_dir: str):
    import os

    os.makedirs(out_dir, exist_ok=True)
    icon = make_app_icon(256)
    for n in (16, 32, 48, 128, 256):
        icon.pixmap(n, n).save(os.path.join(out_dir, f"icon{n}.png"))
    icon.pixmap(256, 256).save(os.path.join(out_dir, "icon.png"))
    icon.pixmap(256, 256).save(os.path.join(out_dir, "icon.ico"), "ICO")
