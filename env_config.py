#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Глобальные настройки — config.json + опционально .env"""

import os
from pathlib import Path
from typing import List

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

_DATA = Path(os.getenv("DATA_DIR", "data"))
USERS_DB = _DATA / "users.db"


def _parse_ids(raw: str) -> List[int]:
    if not raw:
        return []
    return [int(p.strip()) for p in raw.replace(";", ",").split(",") if p.strip().isdigit()]


class EnvConfig:
    DATA_DIR = _DATA
    USERS_DB = USERS_DB

    bot_token: str = os.getenv("BOT_TOKEN", "")
    admin_ids: List[int] = _parse_ids(os.getenv("ADMIN_IDS", ""))
    news_channel: str = os.getenv("NEWS_CHANNEL", "@plrkbotnews")
    cryptopay_token: str = os.getenv("CRYPTOPAY_TOKEN", "")
    cryptopay_testnet: bool = os.getenv("CRYPTOPAY_TESTNET", "").lower() in ("1", "true", "yes")
    web_host: str = os.getenv("WEB_HOST", "127.0.0.1")
    web_port: int = int(os.getenv("WEB_PORT", "8080") or "8080")
    web_panel_token: str = os.getenv("WEB_PANEL_TOKEN", "")

    @classmethod
    def load_from_config_json(cls):
        """Подхватить token и admin_ids из config.json — запуск без .env."""
        try:
            from config_manager import ConfigManager
            cm = ConfigManager("config.json")
            if not cls.bot_token:
                cls.bot_token = cm.get("telegram", "bot_token", default="") or ""
            if not cls.admin_ids:
                cls.admin_ids = list(cm.get("telegram", "admin_ids", default=[]) or [])
            if not cls.cryptopay_token:
                cls.cryptopay_token = cm.get("cryptopay", "token", default="") or ""
            if cm.get("cryptopay", "testnet", default=None) is not None:
                cls.cryptopay_testnet = bool(cm.get("cryptopay", "testnet", default=False))
        except Exception:
            pass

    @classmethod
    def ensure_dirs(cls):
        cls.DATA_DIR.mkdir(parents=True, exist_ok=True)
        (cls.DATA_DIR / "users").mkdir(parents=True, exist_ok=True)

    @classmethod
    def is_super_admin(cls, user_id: int) -> bool:
        return user_id in cls.admin_ids
