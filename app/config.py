"""配置管理：环境变量 > config.ini > 默认值。

环境变量：GRADE_MANAGER_DB / GRADE_MANAGER_THEME / GRADE_MANAGER_LOG_LEVEL
配置文件：项目根目录 config.ini（可选，见 config.example.ini）
"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    db_path: str = "grade_manager.db"
    theme: str = "nordic"
    log_level: str = "INFO"
    log_file: str = "logs/grade_manager.log"
    page_size: int = 50


def load_config(path: str | Path | None = None) -> Config:
    cfg = Config()
    ini = Path(path) if path else ROOT / "config.ini"
    if ini.exists():
        parser = configparser.ConfigParser()
        parser.read(ini, encoding="utf-8")
        if parser.has_section("app"):
            app = parser["app"]
            cfg.db_path = app.get("db_path", cfg.db_path)
            cfg.theme = app.get("theme", cfg.theme)
            cfg.log_level = app.get("log_level", cfg.log_level)
            cfg.log_file = app.get("log_file", cfg.log_file)
            cfg.page_size = app.getint("page_size", cfg.page_size)
    cfg.db_path = os.environ.get("GRADE_MANAGER_DB", cfg.db_path)
    cfg.theme = os.environ.get("GRADE_MANAGER_THEME", cfg.theme)
    cfg.log_level = os.environ.get("GRADE_MANAGER_LOG_LEVEL", cfg.log_level)
    return cfg
