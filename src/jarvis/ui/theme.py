"""Three switchable Stark HUD theme palettes (stark_gold / arc_cyan / combat_red)."""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtGui import QColor

from jarvis.core.state import JarvisState


@dataclass(frozen=True)
class ThemePalette:
    id: str
    name: str
    bg_base: str
    bg_panel: str
    bg_panel_alt: str
    bg_input: str
    primary: str
    secondary: str
    accent_ok: str
    accent_warn: str
    accent_err: str
    text_primary: str
    text_secondary: str
    border_subtle: str
    core_primary: QColor
    core_secondary: QColor


THEMES: dict[str, ThemePalette] = {
    "stark_gold": ThemePalette(
        id="stark_gold",
        name="斯塔克金青 (Mark LXXXV)",
        bg_base="#05080f",
        bg_panel="rgba(10, 18, 30, 0.90)",
        bg_panel_alt="rgba(18, 28, 44, 0.88)",
        bg_input="#070e18",
        primary="#f5b041",
        secondary="#00e5ff",
        accent_ok="#00ff9d",
        accent_warn="#fbbf24",
        accent_err="#ef4444",
        text_primary="#f0f6fc",
        text_secondary="#9ab0c7",
        border_subtle="rgba(245, 176, 65, 0.28)",
        core_primary=QColor(245, 176, 65),
        core_secondary=QColor(0, 229, 255),
    ),
    "arc_cyan": ThemePalette(
        id="arc_cyan",
        name="电弧青蓝 (Arc Reactor)",
        bg_base="#040912",
        bg_panel="rgba(8, 20, 36, 0.90)",
        bg_panel_alt="rgba(12, 28, 48, 0.88)",
        bg_input="#06101d",
        primary="#00e5ff",
        secondary="#38bdf8",
        accent_ok="#00ff9d",
        accent_warn="#f59e0b",
        accent_err="#ef4444",
        text_primary="#e6f4ff",
        text_secondary="#8ba8c4",
        border_subtle="rgba(0, 229, 255, 0.26)",
        core_primary=QColor(0, 229, 255),
        core_secondary=QColor(168, 85, 247),
    ),
    "combat_red": ThemePalette(
        id="combat_red",
        name="战备绯红 (Hulkbuster)",
        bg_base="#0b0507",
        bg_panel="rgba(28, 10, 14, 0.90)",
        bg_panel_alt="rgba(40, 14, 18, 0.88)",
        bg_input="#12070a",
        primary="#ff4d4f",
        secondary="#f59e0b",
        accent_ok="#2dd4bf",
        accent_warn="#fbbf24",
        accent_err="#ff2a2a",
        text_primary="#fff1f2",
        text_secondary="#c9a1a6",
        border_subtle="rgba(255, 77, 79, 0.30)",
        core_primary=QColor(255, 77, 79),
        core_secondary=QColor(245, 176, 65),
    ),
}

# Legacy convenience constants
ACCENT_CYAN = "#00e5ff"
ACCENT_BLUE = "#38bdf8"
ACCENT_EMERALD = "#00ff9d"
ACCENT_GOLD = "#f5b041"
TEXT_PRIMARY = "#f0f6fc"
TEXT_SECONDARY = "#9ab0c7"

STATE_COLORS: dict[JarvisState, QColor] = {
    JarvisState.IDLE: QColor(0, 229, 255),
    JarvisState.LISTENING: QColor(0, 255, 157),
    JarvisState.THINKING: QColor(168, 85, 247),
    JarvisState.RESEARCHING: QColor(56, 189, 248),
    JarvisState.SPEAKING: QColor(245, 176, 65),
    JarvisState.INTERRUPTED: QColor(239, 68, 68),
    JarvisState.ERROR: QColor(239, 68, 68),
}


def get_theme(theme_id: str) -> ThemePalette:
    return THEMES.get(theme_id, THEMES["stark_gold"])


def build_qss(theme_id: str = "stark_gold") -> str:
    t = get_theme(theme_id)
    return f"""
QMainWindow, QDialog {{
    background-color: {t.bg_base};
    color: {t.text_primary};
    font-family: 'Segoe UI', 'Microsoft YaHei UI', sans-serif;
}}
QWidget {{
    color: {t.text_primary};
    font-family: 'Segoe UI', 'Microsoft YaHei UI', sans-serif;
}}
QFrame#HudTopBar {{
    background-color: {t.bg_input};
    border-bottom: 1px solid {t.border_subtle};
}}
QFrame#HudPanel {{
    background-color: rgba(7, 14, 26, 0.72);
    border: 1px solid {t.border_subtle};
    border-radius: 12px;
}}
QFrame#HudSubCard {{
    background-color: rgba(12, 22, 38, 0.76);
    border: 1px solid {t.border_subtle};
    border-radius: 9px;
}}
QFrame#DockBar {{
    background-color: rgba(6, 12, 22, 0.88);
    border-top: 1px solid {t.border_subtle};
}}
QLabel#BrandTitle {{
    color: {t.primary};
    font-family: 'Consolas', 'JetBrains Mono', monospace;
    font-size: 14px;
    font-weight: bold;
    letter-spacing: 2px;
}}
QLabel#SectionTitle {{
    color: {t.primary};
    font-family: 'Consolas', 'JetBrains Mono', monospace;
    font-size: 10px;
    font-weight: bold;
    letter-spacing: 1.5px;
}}
QLabel#StatusPill {{
    background-color: rgba(0, 229, 255, 0.10);
    border: 1px solid {t.secondary};
    border-radius: 10px;
    padding: 3px 10px;
    font-family: 'Consolas', 'Microsoft YaHei UI', monospace;
    font-size: 11px;
    color: {t.secondary};
}}
QLabel#StatusPillOk {{
    background-color: rgba(0, 255, 157, 0.10);
    border: 1px solid {t.accent_ok};
    border-radius: 10px;
    padding: 3px 10px;
    font-family: 'Consolas', 'Microsoft YaHei UI', monospace;
    font-size: 11px;
    color: {t.accent_ok};
}}
QProgressBar {{
    background-color: {t.bg_input};
    border: 1px solid {t.border_subtle};
    border-radius: 4px;
    height: 7px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.primary}, stop:1 {t.secondary});
    border-radius: 3px;
}}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {t.bg_input};
    color: {t.text_primary};
    border: 1px solid {t.border_subtle};
    border-radius: 7px;
    padding: 6px 10px;
    font-size: 13px;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border: 1px solid {t.primary};
}}
QPushButton {{
    background-color: rgba(255, 255, 255, 0.04);
    color: {t.secondary};
    border: 1px solid {t.border_subtle};
    border-radius: 7px;
    padding: 6px 11px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: rgba(255, 255, 255, 0.10);
    border-color: {t.primary};
    color: {t.primary};
}}
QPushButton#PrimaryBtn {{
    background-color: {t.primary};
    color: #05080f;
    border: 1px solid {t.primary};
    font-weight: bold;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: {t.secondary};
    border-color: {t.secondary};
}}
QPushButton#DangerBtn {{
    background-color: rgba(239, 68, 68, 0.14);
    color: #fca5a5;
    border: 1px solid rgba(239, 68, 68, 0.55);
}}
QPushButton#DangerBtn:hover {{
    background-color: rgba(239, 68, 68, 0.35);
    color: #ffffff;
}}
QPushButton#MicBtnActive {{
    background-color: rgba(0, 255, 157, 0.22);
    color: {t.accent_ok};
    border: 1px solid {t.accent_ok};
}}
QTabWidget::pane {{
    border: 1px solid {t.border_subtle};
    background-color: {t.bg_panel};
    border-radius: 8px;
}}
QTabBar::tab {{
    background-color: {t.bg_input};
    color: {t.text_secondary};
    border: 1px solid {t.border_subtle};
    padding: 7px 12px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 3px;
    font-size: 12px;
}}
QTabBar::tab:selected {{
    background-color: {t.bg_panel};
    color: {t.primary};
    border-bottom-color: transparent;
}}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 7px; }}
QScrollBar::handle:vertical {{ background: {t.border_subtle}; border-radius: 3px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {t.primary}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QListWidget {{
    background-color: {t.bg_input};
    border: 1px solid {t.border_subtle};
    border-radius: 6px;
    padding: 4px;
}}
QListWidget::item {{ padding: 6px; border-radius: 4px; }}
QListWidget::item:selected {{ background-color: rgba(245, 176, 65, 0.18); color: {t.primary}; }}
"""


HUD_QSS = build_qss("stark_gold")
