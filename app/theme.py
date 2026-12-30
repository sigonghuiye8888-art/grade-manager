"""配色系统：电影胶片渐变色板 -> Tkinter/ttk 主题。

色板取自项目统一的 10 组电影胶片配色，按气质选用：
- Nordic Winter（学习备考，浅色清冷）——默认
- Seoul Afterglow（工具效率，暖粉橙）
- Tokyo Midnight（深色沉浸）
每组四色用法：色1 浅底 / 色2 强调主按钮 / 色3 辅助图表 / 色4 深色文字与暗部，
在此基础上派生完整的语义色（背景、卡片、边框、成功/警告/危险等）。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    name: str
    label: str
    dark: bool
    bg: str            # 窗口底色
    surface: str       # 卡片/面板
    surface_alt: str   # 表格交替行
    text: str
    muted: str
    accent: str        # 主按钮/强调
    accent_hover: str
    on_accent: str
    secondary: str     # 辅助/图表第二色
    border: str
    header_bg: str     # 表头
    header_fg: str
    selected_bg: str
    selected_fg: str
    success: str
    warning: str
    danger: str
    danger_bg: str     # 挂科行底色
    chart_colors: tuple


NORDIC_WINTER = Theme(
    name="nordic", label="Nordic Winter · 北欧冬日", dark=False,
    bg="#eef3f6", surface="#ffffff", surface_alt="#f4f8fa",
    text="#22333f", muted="#6b7f8d",
    accent="#3e6e8e", accent_hover="#335c78", on_accent="#ffffff",
    secondary="#8fb4c7", border="#d3dee6",
    header_bg="#33566e", header_fg="#ffffff",
    selected_bg="#cfe2ee", selected_fg="#1d3342",
    success="#2e7d5b", warning="#b97a1e", danger="#c0392b", danger_bg="#fdecea",
    chart_colors=("#3e6e8e", "#8fb4c7", "#5b8a72", "#c9a86a", "#7a6fa0", "#b97a1e"),
)

SEOUL_AFTERGLOW = Theme(
    name="seoul", label="Seoul Afterglow · 首尔余晖", dark=False,
    bg="#fdf3ec", surface="#fffaf5", surface_alt="#fbeee2",
    text="#402b26", muted="#96736a",
    accent="#d96c4f", accent_hover="#c2573c", on_accent="#ffffff",
    secondary="#e8a37c", border="#f0d8c8",
    header_bg="#8a4a3a", header_fg="#fff6ef",
    selected_bg="#f8dcc9", selected_fg="#4a2c22",
    success="#4c7a4f", warning="#b97a1e", danger="#c0392b", danger_bg="#fdecea",
    chart_colors=("#d96c4f", "#e8a37c", "#c97b8a", "#8a9a5b", "#e0b45c", "#7a6fa0"),
)

TOKYO_MIDNIGHT = Theme(
    name="tokyo", label="Tokyo Midnight · 东京午夜", dark=True,
    bg="#161a2e", surface="#1f2440", surface_alt="#252b4a",
    text="#e8eaf6", muted="#9aa3c7",
    accent="#7c6fd6", accent_hover="#6a5cc4", on_accent="#ffffff",
    secondary="#4fc3d9", border="#343b63",
    header_bg="#2a3060", header_fg="#e8eaf6",
    selected_bg="#3d4480", selected_fg="#ffffff",
    success="#4cc38a", warning="#e0b45c", danger="#ff7a72", danger_bg="#4a2438",
    chart_colors=("#7c6fd6", "#4fc3d9", "#4cc38a", "#e0b45c", "#e08ac3", "#8fb4c7"),
)

THEMES = {t.name: t for t in (NORDIC_WINTER, SEOUL_AFTERGLOW, TOKYO_MIDNIGHT)}
DEFAULT_THEME = "nordic"

FONT = "Microsoft YaHei UI"
FONT_FALLBACKS = ("Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "SimHei")


def apply_theme(root, theme: Theme) -> None:
    """把主题应用到 ttk Style 与根窗口。"""
    from tkinter import ttk

    root.configure(bg=theme.bg)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")  # clam 可完整自定义颜色，跨平台一致
    except Exception:
        pass

    style.configure(".", background=theme.bg, foreground=theme.text,
                    font=(FONT, 10), bordercolor=theme.border)
    style.configure("TFrame", background=theme.bg)
    style.configure("Card.TFrame", background=theme.surface)
    style.configure("TLabel", background=theme.bg, foreground=theme.text)
    style.configure("Card.TLabel", background=theme.surface, foreground=theme.text)
    style.configure("Muted.TLabel", background=theme.bg, foreground=theme.muted, font=(FONT, 9))
    style.configure("Title.TLabel", background=theme.bg, foreground=theme.text,
                    font=(FONT, 18, "bold"))
    style.configure("Subtitle.TLabel", background=theme.bg, foreground=theme.muted, font=(FONT, 10))
    style.configure("Stat.TLabel", background=theme.surface, foreground=theme.accent,
                    font=(FONT, 20, "bold"))
    style.configure("StatName.TLabel", background=theme.surface,
                    foreground=theme.muted, font=(FONT, 9))

    style.configure("TButton", background=theme.surface, foreground=theme.text,
                    bordercolor=theme.border, padding=(10, 5), relief="flat")
    style.map("TButton",
              background=[("active", theme.surface_alt), ("pressed", theme.selected_bg)],
              foreground=[("disabled", theme.muted)])
    style.configure("Accent.TButton", background=theme.accent, foreground=theme.on_accent,
                    bordercolor=theme.accent, padding=(12, 6), font=(FONT, 10, "bold"))
    style.map("Accent.TButton",
              background=[("active", theme.accent_hover), ("pressed", theme.accent_hover)],
              foreground=[("disabled", theme.muted)])
    style.configure("Danger.TButton", background=theme.surface, foreground=theme.danger,
                    bordercolor=theme.border, padding=(10, 5))
    style.map("Danger.TButton", background=[("active", theme.danger_bg)])

    style.configure("TEntry", fieldbackground=theme.surface, foreground=theme.text,
                    bordercolor=theme.border, insertcolor=theme.text, padding=5)
    style.configure("TCombobox", fieldbackground=theme.surface, foreground=theme.text,
                    bordercolor=theme.border, arrowcolor=theme.muted, padding=4)
    style.map("TCombobox", fieldbackground=[("readonly", theme.surface)])
    style.configure("TSpinbox", fieldbackground=theme.surface, foreground=theme.text,
                    bordercolor=theme.border, arrowcolor=theme.muted, padding=4)
    style.configure("TCheckbutton", background=theme.bg, foreground=theme.text)

    style.configure("TNotebook", background=theme.bg, bordercolor=theme.border)
    style.configure("TNotebook.Tab", background=theme.surface_alt, foreground=theme.muted,
                    padding=(16, 7), font=(FONT, 10))
    style.map("TNotebook.Tab",
              background=[("selected", theme.surface)],
              foreground=[("selected", theme.accent)])

    style.configure("Treeview", background=theme.surface, fieldbackground=theme.surface,
                    foreground=theme.text, rowheight=28, bordercolor=theme.border,
                    font=(FONT, 10))
    style.configure("Treeview.Heading", background=theme.header_bg, foreground=theme.header_fg,
                    font=(FONT, 10, "bold"), padding=(6, 6), relief="flat")
    style.map("Treeview",
              background=[("selected", theme.selected_bg)],
              foreground=[("selected", theme.selected_fg)])
    style.map("Treeview.Heading", background=[("active", theme.accent)])

    style.configure("Vertical.TScrollbar", background=theme.surface_alt,
                    troughcolor=theme.bg, bordercolor=theme.border, arrowcolor=theme.muted)
    style.configure("Horizontal.TScrollbar", background=theme.surface_alt,
                    troughcolor=theme.bg, bordercolor=theme.border, arrowcolor=theme.muted)
    style.configure("TLabelframe", background=theme.surface, bordercolor=theme.border)
    style.configure("TLabelframe.Label", background=theme.surface, foreground=theme.accent,
                    font=(FONT, 10, "bold"))
    style.configure("TSeparator", background=theme.border)
