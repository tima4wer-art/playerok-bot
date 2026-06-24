#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Пул BotManager — отдельный автобот на каждого пользователя."""

import threading
from typing import Callable, Dict, Optional

from bot_engine import BotManager
from user_config import UserConfigManager
from user_database import UserDatabase


class BotRegistry:
    def __init__(self, user_db: UserDatabase):
        self.user_db = user_db
        self._managers: Dict[int, BotManager] = {}
        self._lock = threading.Lock()
        self._global_notify: Optional[Callable[..., None]] = None

    def set_global_notify(self, callback: Callable[..., None]):
        self._global_notify = callback

    def get_manager(self, telegram_id: int) -> BotManager:
        with self._lock:
            if telegram_id not in self._managers:
                cm = UserConfigManager(telegram_id, self.user_db)
                mgr = BotManager(cm=cm, user_id=telegram_id)
                uid = telegram_id

                def _notify(text: str, reply_markup=None, u=uid):
                    if self._global_notify:
                        self._global_notify(u, text, reply_markup)

                mgr.on_notify = _notify
                self._managers[telegram_id] = mgr
            return self._managers[telegram_id]

    def reload_manager(self, telegram_id: int):
        with self._lock:
            if telegram_id in self._managers:
                self._managers[telegram_id].reload_config()
            else:
                self.get_manager(telegram_id)

    def request_reconnect(self, telegram_id: int):
        mgr = self.get_manager(telegram_id)
        mgr.request_reconnect()

    def stop_user(self, telegram_id: int):
        mgr = self._managers.get(telegram_id)
        if mgr and mgr.is_running():
            mgr.stop()

    def stop_all(self):
        with self._lock:
            for mgr in self._managers.values():
                if mgr.is_running():
                    mgr.stop()
