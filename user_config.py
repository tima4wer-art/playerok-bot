#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Конфиг одного пользователя (без общего config.json)."""

from typing import Any

from config_manager import ConfigManager
from user_database import UserDatabase


class UserConfigManager(ConfigManager):
    def __init__(self, telegram_id: int, user_db: UserDatabase):
        self.telegram_id = telegram_id
        self.user_db = user_db
        self.path = None
        self.orders_db_path = user_db.orders_db_path(telegram_id)
        self.config = user_db.load_config(telegram_id)

    def reload(self) -> dict:
        self.config = self.user_db.load_config(self.telegram_id)
        return self.config

    def save(self) -> None:
        self.user_db.save_config(self.telegram_id, self.config)
