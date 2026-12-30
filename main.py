#!/usr/bin/env python3
"""入口：组装配置、日志、数据库与 UI（依赖注入，便于测试替换）。"""
from __future__ import annotations

import argparse
import sys
import tkinter as tk

from app.config import load_config
from app.database import Database
from app.logging_setup import setup_logging
from app.theme import THEMES, apply_theme
from app.ui.login import LoginWindow
from app.ui.main_window import MainWindow


def enable_hidpi() -> None:
    """在 Windows 高分屏（125%/150%/2K/4K）下启用进程级 DPI 感知，消除字体与图表发虚。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="成绩管理系统 Grade Manager")
    parser.add_argument("--db", help="数据库路径（覆盖配置）")
    parser.add_argument("--theme", choices=list(THEMES), help="主题（覆盖配置）")
    args = parser.parse_args()

    config = load_config()
    if args.db:
        config.db_path = args.db
    logger = setup_logging(config.log_level, config.log_file)
    db = Database(config.db_path)
    theme_name = args.theme or db.get_setting("theme") or config.theme
    theme = THEMES.get(theme_name, THEMES["nordic"])
    logger.info("启动 Grade Manager，db=%s theme=%s", config.db_path, theme.name)

    enable_hidpi()
    root = tk.Tk()
    apply_theme(root, theme)
    LoginWindow(
        root,
        db,
        theme,
        on_success=lambda user: MainWindow(root, db, user, theme, config),
    )
    root.mainloop()


if __name__ == "__main__":
    main()
