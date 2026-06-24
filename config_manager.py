#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import copy
import os
import re
import html
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_CONFIG: Dict[str, Any] = {
    "telegram": {
        "bot_token": "",
        "admin_ids": [],
    },
    "playerok_jwt_token": "",
    "playerok_cookies": "",
    "playerok": {"login": "", "password": ""},
    "vexboost": {"api_key": "", "api_url": "https://vexboost.ru/api/v2"},
    "накрутка": {},
    "settings": {
        "check_interval": 5,
        "orders_poll_interval": 5,
        "status_check_interval": 30,
        "auto_confirm_links": True,
        "enable_chat_viewing": False,
        "auto_relist_boost": False,
        "auto_relist_goods": True,
        "auto_confirm_goods": True,
        "relist_priority": "free",
        "relist_ask_before": False,
        "auto_restore_items": {
            "sold": True,
            "expired": False,
            "all": True,
            "included": [],
            "excluded": [],
        },
        "auto_bump_items": {
            "enabled": False,
            "interval": 3600,
            "all": True,
            "included": [],
            "excluded": [],
            "last_time": "",
        },
        "auto_complete_deals": {
            "enabled": False,
            "all": True,
            "included": [],
            "excluded": [],
        },
        "auto_deliveries": [],
        "playerok_proxy": "",
        "playerok_proxies": [],
        "telegram_proxy": "",
        "connection_mode": "proxy",
        "playerok_user_agent": "",
        "muted_chat_ids": [],
        "auto_review_thanks": True,
        "refill_reminder_enabled": True,
        "refill_reminder_days": 7,
        "refill_reminder_max": 2,
    },
    "profit": {
        "sale_fee_percent": 20,
        "sale_fee_by_category": {
            "telegram": 20,
            "tiktok": 20,
            "default": 20
        },
        "use_playerok_api_fees": False,
        "withdrawal_fee_percent": 6,
        "withdrawal_min_amount": 500,
        "premium_fee_default": 25,
        "premium_reference_price": 120,
        "premium_fee_by_price": [
            {"item_price": 120, "premium_fee": 25},
            {"item_price": 75, "premium_fee": 16}
        ],
        "premium_always": True,
        "usd_to_rub": 100
    },
    "messages": {
        "welcome": {"mode": "preset", "preset": 1, "custom": ""},
        "accepted": {"mode": "preset", "preset": 1, "custom": ""},
        "completed": {"mode": "preset", "preset": 1, "custom": ""},
        "goods": {"mode": "preset", "preset": 1, "custom": ""},
        "review_thanks": {"mode": "preset", "preset": 1, "custom": ""},
        "refill_reminder": {"mode": "preset", "preset": 1, "custom": ""},
    },
}

MESSAGE_PRESETS = {
    "welcome": {
        1: (
            "👋 Спасибо за покупку!\n\n"
            "Услуга: {service}\n"
            "Количество: {quantity}\n"
            "🆔 Номер заказа: {order_id}\n\n"
            "Пожалуйста, отправьте ссылку на профиль/канал, "
            "куда нужно добавить {quantity}.\n\n"
            "ℹ️ Чтобы снова узнать номер заказа — напишите в чат: id"
        ),
        2: (
            "Здравствуйте! Ваш заказ принят.\n"
            "Товар: {service} × {quantity}\n"
            "🆔 Номер: {order_id}\n\n"
            "Пришлите ссылку для выполнения заказа.\n"
            "Номер заказа снова: напишите id"
        ),
        3: (
            "🎉 Привет! Рад, что вы выбрали нас!\n\n"
            "📦 {service}\n"
            "🔢 Кол-во: {quantity}\n"
            "🆔 Заказ: {order_id}\n\n"
            "📎 Жду ссылку — и сразу приступаю к работе!\n"
            "❓ Номер заказа: напишите id"
        ),
    },
    "accepted": {
        1: (
            "✅ Заказ принят! Он будет выполнен в течение некоторого времени.\n"
            "🆔 Номер заказа: {order_id}"
        ),
        2: (
            "✅ Ваш заказ в работе!\n"
            "🆔 Номер: {order_id}\n"
            "Обычно выполнение занимает от 30 минут до нескольких часов. "
            "Я сообщу, когда всё будет готово."
        ),
        3: (
            "⏳ Принято! Начинаю выполнение.\n"
            "🆔 Заказ: {order_id}"
        ),
    },
    "completed": {
        1: (
            "🎊 Все готово! Заказ выполнен. Спасибо за покупку!\n\n"
            "🆔 Номер заказа: {order_id}\n"
            "♻️ Дозаказ (если списались): {refill_command}\n"
            "ℹ️ Номер снова: напишите id"
        ),
        2: (
            "✅ Заказ успешно выполнен!\n"
            "Буду рад, если оставите отзыв. Хорошего дня!\n\n"
            "🆔 Номер заказа: {order_id}\n"
            "♻️ Если подписчики списались, напишите:\n"
            "{refill_command}\n\n"
            "ℹ️ Узнать номер снова: напишите id"
        ),
        3: (
            "🚀 Готово! Приятного пользования!\n\n"
            "🆔 Заказ: {order_id}\n"
            "♻️ Дозаказ: {refill_command}\n"
            "ℹ️ Номер заказа: напишите id"
        ),
    },
    "goods": {
        1: (
            "👋 Спасибо за покупку!\n\n"
            "Товар: {service}\n\n"
            "{item_sent}"
        ),
        2: (
            "✅ Заказ получен!\n"
            "{service} — готовлю к выдаче, ожидайте сообщения."
        ),
        3: "🎉 Спасибо! Ваш заказ принят, скоро выполню!",
    },
    "review_thanks": {
        1: (
            "⭐ Спасибо за отличный отзыв!\n"
            "Очень приятно работать с вами. Жду снова! 🙏"
        ),
        2: (
            "🌟 Благодарю за 5 звёзд!\n"
            "Буду рад помочь снова — обращайтесь!"
        ),
        3: (
            "💫 Спасибо за высокую оценку!\n"
            "Хорошего дня и удачных продаж!"
        ),
    },
    "refill_reminder": {
        1: (
            "👋 Напоминаю: если подписчики списались, можно оформить дозаказ:\n"
            "{refill_command}\n\n"
            "ℹ️ Номер заказа: напишите id"
        ),
        2: (
            "♻️ Дозаказ доступен, если количество уменьшилось.\n"
            "Напишите: {refill_command}"
        ),
        3: (
            "ℹ️ Напоминание о дозаказе (только для накрутки):\n"
            "{refill_command}"
        ),
    },
}


def _normalize_for_match(text: str) -> str:
    """Нормализация названия лота / ключевой фразы для сравнения."""
    if not text:
        return ""
    t = text.lower().replace("ё", "е")
    typos = {
        "телкграмм": "telegram",
        "телеграмм": "telegram",
        "телеграм": "telegram",
        "telegramm": "telegram",
        "инстаграмм": "instagram",
        "инстаграм": "instagram",
        "ютуб": "youtube",
    }
    for src, dst in typos.items():
        t = t.replace(src, dst)
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return " ".join(t.split())


_MATCH_STOP_WORDS = frozenset({
    "дня", "день", "дней", "без", "для", "the", "and", "or", "в", "на", "и", "или",
})


def _significant_tokens(text: str) -> List[str]:
    words = _normalize_for_match(text).split()
    return [w for w in words if len(w) >= 3 and w not in _MATCH_STOP_WORDS and not w.isdigit()]


def _word_fuzzy_match(keyword_word: str, name_words: List[str]) -> bool:
    if not keyword_word:
        return False
    for nw in name_words:
        if keyword_word == nw:
            return True
        stem = min(5, len(keyword_word), len(nw))
        if stem >= 4 and keyword_word[:stem] == nw[:stem]:
            return True
    return False


def _boost_match_score(keyword: str, service_name: str) -> float:
    """0..1 — насколько название лота подходит под ключевую фразу накрутки."""
    kw_norm = _normalize_for_match(keyword)
    name_norm = _normalize_for_match(service_name)
    if not kw_norm or not name_norm:
        return 0.0
    if kw_norm in name_norm:
        return 1.0

    kw_tokens = _significant_tokens(keyword)
    if not kw_tokens:
        kw_tokens = [w for w in kw_norm.split() if len(w) >= 3]

    name_words = name_norm.split()
    if not kw_tokens:
        return 0.0

    matched = sum(1 for t in kw_tokens if _word_fuzzy_match(t, name_words))
    ratio = matched / len(kw_tokens)

    # Для накрутки все значимые слова фразы должны быть в названии лота.
    if ratio < 1.0:
        return ratio * 0.4

    return 0.95


def deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class ConfigManager:
    def __init__(self, path: str = "config.json"):
        self.path = Path(path)
        self.config = self.load()

    def load(self) -> dict:
        if self.path.exists():
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged = deep_merge(DEFAULT_CONFIG, data)
            self._migrate_legacy_products(merged)
            self._migrate_proxies(merged)
            return merged
        return copy.deepcopy(DEFAULT_CONFIG)

    def _migrate_proxies(self, cfg: dict):
        from proxy_utils import dedupe_proxies, normalize_proxy_input

        settings = cfg.setdefault("settings", {})
        legacy = normalize_proxy_input(settings.get("playerok_proxy") or "")
        stored = [
            normalize_proxy_input(p)
            for p in (settings.get("playerok_proxies") or [])
            if normalize_proxy_input(p)
        ]
        if not stored and legacy:
            stored = [legacy]
        elif legacy and legacy not in stored:
            stored.insert(0, legacy)
        stored = dedupe_proxies(stored)
        settings["playerok_proxies"] = stored
        settings["playerok_proxy"] = stored[0] if stored else ""

    def get_playerok_proxies(self) -> List[str]:
        from proxy_utils import dedupe_proxies, normalize_proxy_input

        settings = self.get("settings", default={}) or {}
        stored = [
            normalize_proxy_input(p)
            for p in (settings.get("playerok_proxies") or [])
            if normalize_proxy_input(p)
        ]
        legacy = normalize_proxy_input(settings.get("playerok_proxy") or "")
        if legacy and legacy not in stored:
            stored.insert(0, legacy)
        return dedupe_proxies(stored)

    def get_connection_mode(self) -> str:
        mode = (self.get("settings", "connection_mode", default="proxy") or "proxy").strip().lower()
        return mode if mode in ("proxy", "vpn") else "proxy"

    def uses_playerok_proxy(self) -> bool:
        return self.get_connection_mode() == "proxy"

    def resolve_telegram_proxy(self) -> str:
        """HTTP-прокси для Telegram API — только из настроек бота."""
        if self.get_connection_mode() == "vpn":
            return ""
        raw = (self.get("settings", "telegram_proxy", default="") or "").strip()
        if raw.lower() in ("-", "none", "нет", "no", "off"):
            return ""
        from proxy_utils import normalize_proxy_input
        return normalize_proxy_input(raw)

    def get_playerok_connect_proxies(self) -> List[str]:
        """Список прокси для подключения к PlayerOK. VPN — прямое соединение."""
        if not self.uses_playerok_proxy():
            return [""]
        return self.get_playerok_proxies()

    def get_primary_connect_proxy(self) -> str:
        """Активный прокси для HTTP-клиента PlayerOK. VPN — пустая строка."""
        proxies = self.get_playerok_connect_proxies()
        return proxies[0] if proxies else ""

    def get_connect_fingerprint(self) -> Tuple[str, Tuple[str, ...]]:
        """Отпечаток настроек подключения — для переподключения при смене режима."""
        return (
            self.get_connection_mode(),
            tuple(self.get_playerok_connect_proxies()),
        )

    def playerok_connection_ready(self) -> bool:
        if self.uses_playerok_proxy():
            return bool(self.get_playerok_proxies())
        return True

    def get_playerok_user_agent(self) -> str:
        return (self.get("settings", "playerok_user_agent", default="") or "").strip()

    def set_playerok_proxies(self, proxies: List[str]) -> None:
        from proxy_utils import dedupe_proxies

        cleaned = dedupe_proxies(proxies)
        self.set("settings", "playerok_proxies", value=cleaned)
        self.set("settings", "playerok_proxy", value=cleaned[0] if cleaned else "")

    def add_playerok_proxy(self, proxy: str) -> bool:
        from proxy_utils import normalize_proxy_input

        norm = normalize_proxy_input(proxy)
        if not norm:
            return False
        proxies = self.get_playerok_proxies()
        if norm in proxies:
            return True
        proxies.append(norm)
        self.set_playerok_proxies(proxies)
        return True

    def remove_playerok_proxy(self, index: int) -> bool:
        proxies = self.get_playerok_proxies()
        if index < 0 or index >= len(proxies):
            return False
        proxies.pop(index)
        self.set_playerok_proxies(proxies)
        return True

    def _migrate_legacy_products(self, cfg: dict):
        """Старый формат «товары» → «накрутка» с keyword = ключ."""
        if cfg.get("накрутка") or not cfg.get("товары"):
            return
        boost = {}
        for key, entry in cfg["товары"].items():
            if isinstance(entry, dict) and entry.get("service_id"):
                boost[key] = {
                    "label": key,
                    "keyword": entry.get("keyword", key).lower(),
                    "service_id": entry["service_id"],
                    "quantity": entry.get("quantity", 1),
                }
        if boost:
            cfg["накрутка"] = boost

    def reload(self) -> dict:
        self.config = self.load()
        return self.config

    def save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)

    def get(self, *keys, default=None):
        node = self.config
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    def set(self, *keys, value) -> None:
        node = self.config
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = value
        self.save()

    def get_message(self, msg_type: str, **kwargs) -> str:
        cfg = self.config["messages"].get(msg_type, {})
        if cfg.get("mode") == "custom" and cfg.get("custom"):
            text = cfg["custom"]
        else:
            preset = int(cfg.get("preset", 1))
            text = MESSAGE_PRESETS[msg_type].get(preset, MESSAGE_PRESETS[msg_type][1])

        aliases = {
            "ITEM_SENT": "item_sent",
            "SERVICE": "service",
            "BUYER": "buyer",
            "ORDER_ID": "order_id",
            "QUANTITY": "quantity",
            "REFILL_COMMAND": "refill_command",
        }
        flat = dict(kwargs)
        for src, dst in aliases.items():
            if dst in kwargs and src not in flat:
                flat[src] = kwargs[dst]
            if src.lower() not in flat and dst in kwargs:
                flat[src.lower()] = kwargs[dst]

        def _ph_replace(match):
            name = match.group(1)
            for key in (name, name.lower(), aliases.get(name.upper(), name.lower())):
                if key in flat and flat[key] is not None:
                    return str(flat[key])
            return ""

        text = re.sub(r"\{\{\s*(\w+)\s*\}\}", _ph_replace, text, flags=re.IGNORECASE)
        stripped = text.strip()
        if not stripped or stripped.upper() in ("{ITEM_SENT}", "{{ITEM_SENT}}", "ITEM_SENT"):
            fallback = flat.get("item_sent") or flat.get("ITEM_SENT")
            if fallback:
                text = str(fallback)
            elif msg_type in MESSAGE_PRESETS:
                text = MESSAGE_PRESETS[msg_type].get(1, stripped)

        try:
            text = text.format(**{k: v for k, v in flat.items() if v is not None})
        except (KeyError, ValueError):
            pass
        text = re.sub(r"\{\{\s*(\w+)\s*\}\}", _ph_replace, text, flags=re.IGNORECASE)
        text = re.sub(r"\{(\w+)\}", _ph_replace, text)
        return text.strip() or MESSAGE_PRESETS.get(msg_type, {}).get(1, "")

    def mask_secret(self, value: str, visible: int = 6) -> str:
        if not value:
            return "не задан"
        if len(value) <= visible * 2:
            return "***"
        return f"{value[:visible]}...{value[-visible:]}"

    def _boost_entry_key(self, entry: dict, group_key: str, index: int) -> str:
        label_part = re.sub(
            r"[^\w\-]", "_", (entry.get("label") or f"{group_key}_{index}").lower()
        )[:24]
        qty = entry.get("quantity", index)
        sid = entry.get("service_id", index)
        return f"{label_part}_{qty}_{sid}"[:48]

    def _normalize_boost_service(self, entry: dict) -> Optional[dict]:
        if not isinstance(entry, dict) or not entry.get("service_id"):
            return None
        return {
            "label": entry.get("label") or "",
            "service_id": int(entry.get("service_id", 0)),
            "quantity": int(entry.get("quantity", 1)),
        }

    def _parse_combo_entry(self, key: str, entry: dict) -> Optional[dict]:
        if not isinstance(entry, dict):
            return None
        services_raw = entry.get("services") or entry.get("items")
        if not services_raw:
            return None
        services = []
        for i, sub in enumerate(services_raw):
            norm = self._normalize_boost_service(sub)
            if norm:
                if not norm["label"]:
                    norm["label"] = f"{key}_{i+1}"
                services.append(norm)
        if not services:
            return None
        keyword = (entry.get("keyword") or key).lower().strip()
        return {
            "config_key": key,
            "label": entry.get("label") or key,
            "keyword": keyword,
            "combo": True,
            "services": services,
            "refill_available": bool(entry.get("refill_available", True)),
        }

    def get_boost_combos(self) -> Dict[str, dict]:
        items = self.config.get("накрутка") or {}
        combos: Dict[str, dict] = {}
        if not isinstance(items, dict):
            return combos
        for key, entry in items.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("combo") and entry.get("services"):
                parsed = self._parse_combo_entry(key, entry)
                if parsed:
                    combos[key] = parsed
            elif entry.get("services") and not entry.get("service_id"):
                parsed = self._parse_combo_entry(key, entry)
                if parsed:
                    combos[key] = parsed
        return combos

    def get_boost_products(self) -> Dict[str, Any]:
        """Одиночные услуги накрутки (не комбо)."""
        items = self.config.get("накрутка") or self.config.get("товары") or {}
        if not isinstance(items, dict):
            return {}

        combo_keys = set(self.get_boost_combos().keys())
        flat: Dict[str, Any] = {}
        for key, entry in items.items():
            if key in combo_keys:
                continue
            if isinstance(entry, list):
                for i, sub in enumerate(entry):
                    if isinstance(sub, dict) and sub.get("service_id"):
                        sub_key = self._boost_entry_key(sub, key, i)
                        flat[sub_key] = sub
            elif isinstance(entry, dict) and entry.get("service_id"):
                flat[self._boost_entry_key(entry, key, 0)] = entry
        return flat

    def _entry_match_score(self, entry: Dict[str, Any], service_name: str) -> float:
        keyword = (entry.get("keyword") or "").strip()
        if not keyword:
            return 0.0
        return _boost_match_score(keyword, service_name)

    def get_boost_product_by_key(self, config_key: str) -> Optional[Dict[str, Any]]:
        if not config_key:
            return None
        for entry in self.iter_boost_products():
            if entry.get("config_key") == config_key:
                return entry
        return None

    def iter_boost_products(self) -> List[Dict[str, Any]]:
        result = []
        for key, combo in self.get_boost_combos().items():
            svc_desc = ", ".join(
                f"{s['label']}×{s['quantity']}" for s in combo["services"][:4]
            )
            result.append({
                "config_key": key,
                "label": combo.get("label") or key,
                "keyword": combo["keyword"],
                "service_id": 0,
                "quantity": len(combo["services"]),
                "combo": True,
                "services": combo["services"],
                "combo_summary": svc_desc,
                "refill_available": bool(combo.get("refill_available", True)),
            })
        for key, entry in self.get_boost_products().items():
            result.append({
                "config_key": key,
                "label": entry.get("label") or key,
                "keyword": (entry.get("keyword") or "").lower().strip(),
                "service_id": int(entry.get("service_id", 0)),
                "quantity": int(entry.get("quantity", 1)),
                "combo": False,
                "refill_available": bool(entry.get("refill_available", True)),
            })
        return result

    def get_auto_restore_items(self) -> Dict[str, Any]:
        """Настройки ♻️ восстановления (как в playerok-universal)."""
        defaults = DEFAULT_CONFIG["settings"]["auto_restore_items"]
        raw = self.get("settings", "auto_restore_items", default={}) or {}
        return {
            "sold": bool(raw.get("sold", defaults.get("sold", True))),
            "expired": bool(raw.get("expired", defaults["expired"])),
            "all": bool(raw.get("all", defaults["all"])),
            "included": list(raw.get("included") or []),
            "excluded": list(raw.get("excluded") or []),
        }

    def get_auto_bump_items(self) -> Dict[str, Any]:
        defaults = DEFAULT_CONFIG["settings"]["auto_bump_items"]
        raw = self.get("settings", "auto_bump_items", default={}) or {}
        return {
            "enabled": bool(raw.get("enabled", defaults["enabled"])),
            "interval": int(raw.get("interval") or defaults["interval"]),
            "all": bool(raw.get("all", defaults["all"])),
            "included": list(raw.get("included") or []),
            "excluded": list(raw.get("excluded") or []),
            "last_time": str(raw.get("last_time") or ""),
        }

    def get_auto_complete_deals(self) -> Dict[str, Any]:
        defaults = DEFAULT_CONFIG["settings"]["auto_complete_deals"]
        raw = self.get("settings", "auto_complete_deals", default={}) or {}
        return {
            "enabled": bool(raw.get("enabled", defaults["enabled"])),
            "all": bool(raw.get("all", defaults["all"])),
            "included": list(raw.get("included") or []),
            "excluded": list(raw.get("excluded") or []),
        }

    def get_auto_deliveries(self) -> List[Dict[str, Any]]:
        return list(self.get("settings", "auto_deliveries", default=[]) or [])

    def set_auto_deliveries(self, deliveries: List[Dict[str, Any]]) -> None:
        self.set("settings", "auto_deliveries", value=deliveries)

    @staticmethod
    def match_item_filters(item_name: str, cfg: Dict[str, Any]) -> bool:
        """Универсальная проверка all / included / excluded."""
        name = (item_name or "").strip().lower()
        if not name:
            return bool(cfg.get("all", True))

        def _matches(phrases_groups: List) -> bool:
            for phrases in phrases_groups:
                if not isinstance(phrases, (list, tuple)):
                    continue
                for phrase in phrases:
                    p = str(phrase or "").strip().lower()
                    if p and (p in name or name == p):
                        return True
            return False

        if _matches(cfg.get("excluded") or []):
            return False
        if cfg.get("all", True):
            return True
        return _matches(cfg.get("included") or [])

    def should_restore_item(self, item_name: str) -> bool:
        return self.match_item_filters(item_name, self.get_auto_restore_items())

    def should_bump_item(self, item_name: str) -> bool:
        return self.match_item_filters(item_name, self.get_auto_bump_items())

    def should_complete_deal(self, item_name: str) -> bool:
        return self.match_item_filters(item_name, self.get_auto_complete_deals())

    def add_filter_phrases(
        self,
        section: str,
        phrases: List[str],
        *,
        excluded: bool = False,
    ) -> bool:
        """Добавить ключевые фразы в included/excluded списка."""
        phrases = [p.strip() for p in phrases if p and str(p).strip()]
        if not phrases:
            return False
        key_map = {
            "restore": "auto_restore_items",
            "bump": "auto_bump_items",
            "complete": "auto_complete_deals",
        }
        cfg_key = key_map.get(section)
        if not cfg_key:
            return False
        getter = {
            "restore": self.get_auto_restore_items,
            "bump": self.get_auto_bump_items,
            "complete": self.get_auto_complete_deals,
        }[section]
        cfg = getter()
        target = "excluded" if excluded else "included"
        cfg.setdefault(target, []).append(phrases)
        self.set("settings", cfg_key, value=cfg)
        return True

    def remove_filter_phrases(self, section: str, index: int, *, excluded: bool = False) -> bool:
        key_map = {
            "restore": ("auto_restore_items", self.get_auto_restore_items),
            "bump": ("auto_bump_items", self.get_auto_bump_items),
            "complete": ("auto_complete_deals", self.get_auto_complete_deals),
        }
        if section not in key_map:
            return False
        cfg_key, getter = key_map[section]
        cfg = getter()
        target = "excluded" if excluded else "included"
        items = cfg.get(target) or []
        if index < 0 or index >= len(items):
            return False
        items.pop(index)
        cfg[target] = items
        self.set("settings", cfg_key, value=cfg)
        return True

    def match_boost_product(self, service_name: str) -> Optional[Dict[str, Any]]:
        if not service_name:
            return None

        min_score = 0.85
        all_entries = self.iter_boost_products()
        scored: List[Tuple[float, Dict[str, Any]]] = []
        for entry in all_entries:
            score = self._entry_match_score(entry, service_name)
            if score >= min_score:
                scored.append((score, entry))

        if not scored:
            return None

        scored.sort(
            key=lambda x: (
                -x[0],
                -len(x[1].get("keyword") or ""),
                0 if x[1].get("combo") else 1,
            )
        )
        candidates_m = [e for _, e in scored]

        if len(candidates_m) == 1:
            return candidates_m[0]

        numbers = [int(n) for n in re.findall(r"\d+", service_name.replace(" ", ""))]
        if numbers:
            for num in numbers:
                for c in candidates_m:
                    if not c.get("combo") and c.get("quantity") == num:
                        return c

        return candidates_m[0]

    def format_boost_product_line(self, key: str, entry: dict) -> str:
        if entry.get("combo"):
            svc = entry.get("combo_summary") or ", ".join(
                f"{s.get('label', '?')}×{s.get('quantity', '?')}"
                for s in (entry.get("services") or [])[:4]
            )
            kw = html.escape(str(entry.get("keyword", key)))
            label = html.escape(str(entry.get("label", key)))
            return f"• <b>{label}</b> 📦 КОМБО\n  🔑 «{kw}» → {html.escape(svc)}"
        kw = html.escape(str(entry.get("keyword", key)))
        sid = entry.get("service_id", "?")
        qty = entry.get("quantity", "?")
        label = html.escape(str(entry.get("label", key)))
        return f"• <b>{label}</b>\n  🔑 «{kw}» → Vex ID {sid}, qty {qty}"

    def add_boost_combo(
        self,
        label: str,
        keyword: str,
        services: List[dict],
        *,
        refill_available: bool = True,
    ) -> tuple:
        norm_services = []
        for i, s in enumerate(services):
            norm = self._normalize_boost_service(s)
            if not norm:
                return False, f"Услуга #{i+1}: нужны service_id и quantity"
            if not norm["label"]:
                norm["label"] = f"{label}_{i+1}"
            norm_services.append(norm)
        if len(norm_services) < 2:
            return False, "Комбо должно содержать минимум 2 услуги"
        entry = {
            "combo": True,
            "label": label.strip(),
            "keyword": keyword.lower().strip(),
            "services": norm_services,
            "refill_available": bool(refill_available),
        }
        if not entry["keyword"]:
            return False, "Укажите keyword (фраза в названии лота)"
        products = self.config.get("накрутка") or {}
        if not isinstance(products, dict):
            products = {}
        base_key = re.sub(r"[^\w\-]", "_", label.lower())[:30] or "combo"
        key = base_key
        n = 1
        while key in products:
            key = f"{base_key}_{n}"
            n += 1
        products[key] = entry
        self.set("накрутка", value=products)
        return True, key

    def add_boost_product(
        self,
        label: str,
        keyword: str,
        service_id: int,
        quantity: int,
        *,
        refill_available: bool = True,
    ) -> tuple:
        """Добавить услугу накрутки. Возвращает (ok, config_key|error)."""
        entry = {
            "label": label.strip(),
            "keyword": keyword.lower().strip(),
            "service_id": int(service_id),
            "quantity": int(quantity),
            "refill_available": bool(refill_available),
        }
        err = _validate_boost_entry(entry)
        if err:
            return False, err

        products = self.config.get("накрутка") or {}
        if not isinstance(products, dict):
            products = {}

        base_key = re.sub(r"[^\w\-]", "_", label.lower())[:30] or "boost"
        key = base_key
        n = 1
        while key in products:
            key = f"{base_key}_{n}"
            n += 1
        products[key] = entry
        self.set("накрутка", value=products)
        return True, key

    def _locate_boost_config_key(
        self, config_key: str
    ) -> Optional[Tuple[str, Optional[int]]]:
        """Найти (storage_key, index_in_list) по config_key из iter_boost_products."""
        if not config_key:
            return None
        products = self.config.get("накрутка") or {}
        if not isinstance(products, dict):
            return None

        if config_key in products:
            return config_key, None

        combo_keys = set(self.get_boost_combos().keys())
        for storage_key, entry in products.items():
            if storage_key in combo_keys:
                continue
            if isinstance(entry, list):
                for i, sub in enumerate(entry):
                    if isinstance(sub, dict) and sub.get("service_id"):
                        if self._boost_entry_key(sub, storage_key, i) == config_key:
                            return storage_key, i
            elif isinstance(entry, dict) and entry.get("service_id"):
                if self._boost_entry_key(entry, storage_key, 0) == config_key:
                    return storage_key, None
        return None

    def remove_boost_product(self, config_key: str) -> tuple:
        """Удалить услугу или комбо по config_key."""
        products = self.config.get("накрутка") or {}
        if not isinstance(products, dict):
            return False, "Пустой конфиг накрутки"

        loc = self._locate_boost_config_key(config_key)
        if not loc:
            return False, "Услуга не найдена"

        storage_key, idx = loc
        entry = products.get(storage_key)
        if entry is None:
            return False, "Услуга не найдена"

        if idx is None:
            del products[storage_key]
        else:
            if not isinstance(entry, list) or idx >= len(entry):
                return False, "Услуга не найдена"
            new_list = [e for i, e in enumerate(entry) if i != idx]
            if new_list:
                products[storage_key] = new_list
            else:
                del products[storage_key]

        self.set("накрутка", value=products)
        return True, "Удалено"

    def update_boost_product(self, config_key: str, body: dict) -> tuple:
        """Обновить услугу или комбо по config_key."""
        products = self.config.get("накрутка") or {}
        if not isinstance(products, dict):
            return False, "Пустой конфиг накрутки"

        loc = self._locate_boost_config_key(config_key)
        if not loc:
            return False, "Услуга не найдена"

        storage_key, idx = loc
        stored = products.get(storage_key)
        if stored is None:
            return False, "Услуга не найдена"

        if idx is None:
            entry = stored
        else:
            if not isinstance(stored, list) or idx >= len(stored):
                return False, "Услуга не найдена"
            entry = stored[idx]

        if not isinstance(entry, dict):
            return False, "Неверный формат записи"

        is_combo = bool(
            entry.get("combo")
            or (entry.get("services") and not entry.get("service_id"))
        )

        if is_combo:
            label = (body.get("label") or entry.get("label") or "").strip()
            keyword = (body.get("keyword") or entry.get("keyword") or "").lower().strip()
            services_raw = body.get("services") or entry.get("services") or []
            norm_services = []
            for i, s in enumerate(services_raw):
                norm = self._normalize_boost_service(s)
                if not norm:
                    return False, f"Услуга #{i+1}: нужны service_id и quantity"
                if not norm["label"]:
                    norm["label"] = f"{label}_{i+1}"
                norm_services.append(norm)
            if len(norm_services) < 2:
                return False, "Комбо должно содержать минимум 2 услуги"
            new_entry = {
                "combo": True,
                "label": label,
                "keyword": keyword,
                "services": norm_services,
                "refill_available": bool(
                    body.get("refill_available", entry.get("refill_available", True))
                ),
            }
        else:
            label = (body.get("label") or entry.get("label") or "").strip()
            keyword = (body.get("keyword") or entry.get("keyword") or "").lower().strip()
            try:
                service_id = int(body.get("service_id", entry.get("service_id", 0)))
                quantity = int(body.get("quantity", entry.get("quantity", 1)))
            except (TypeError, ValueError):
                return False, "service_id и quantity должны быть числами"
            new_entry = {
                "label": label,
                "keyword": keyword,
                "service_id": service_id,
                "quantity": quantity,
                "refill_available": bool(
                    body.get("refill_available", entry.get("refill_available", True))
                ),
            }

        err = _validate_boost_entry(new_entry)
        if err:
            return False, err

        if idx is None:
            products[storage_key] = new_entry
        else:
            products[storage_key][idx] = new_entry

        self.set("накрутка", value=products)
        if is_combo:
            return True, storage_key
        return True, self._boost_entry_key(new_entry, storage_key, idx or 0)


BOOST_MANUAL_HELP = (
    "📝 <b>Одиночная услуга</b> (одна строка):\n"
    "<code>Название|фраза в лоте|Vex ID|кол-во</code>\n"
    "Пример:\n"
    "<code>TG подписчики|Telegram Подписчики|2833|1000</code>\n\n"
    "📦 <b>Комбо</b> (несколько строк):\n"
    "<code>Название|фраза в лоте -</code>\n"
    "<code>Просмотры 111 2000</code>\n"
    "<code>Лайки 222 100</code>\n"
    "Строка с «-» в конце — комбо. Далее: название Vex, ID, кол-во через пробел."
)


def _parse_boost_service_line(line: str) -> Optional[dict]:
    """Разбор строки услуги: «Название Vex id кол-во»."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "|" in line:
        parts = [p.strip() for p in line.split("|")]
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            return {
                "label": parts[0],
                "service_id": int(parts[1]),
                "quantity": int(parts[2]),
            }
    tokens = line.split()
    if len(tokens) >= 3 and tokens[-1].isdigit() and tokens[-2].isdigit():
        return {
            "label": " ".join(tokens[:-2]),
            "service_id": int(tokens[-2]),
            "quantity": int(tokens[-1]),
        }
    return None


def _parse_boost_header_line(line: str) -> tuple:
    """Первая строка комбо: label|keyword - или keyword -"""
    line = line.strip()
    is_combo = line.endswith("-")
    if is_combo:
        line = line[:-1].strip()
    if "|" in line:
        parts = [p.strip() for p in line.split("|", 1)]
        if len(parts) == 2:
            return parts[0], parts[1].lower(), is_combo
        return parts[0], parts[0].lower(), is_combo
    return line, line.lower(), is_combo


def parse_boost_manual_text(text: str) -> Tuple[Optional[dict], str]:
    """
    Разбор ручного ввода услуги накрутки.
    Возвращает (entry, error). entry готов для add_boost_product/add_boost_combo.
    """
    lines = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return None, "Введите данные услуги"

    if len(lines) == 1:
        line = lines[0]
        if "|" in line:
            parts = [p.strip() for p in line.split("|")]
            if len(parts) == 4 and parts[2].isdigit() and parts[3].isdigit():
                return {
                    "label": parts[0],
                    "keyword": parts[1].lower(),
                    "service_id": int(parts[2]),
                    "quantity": int(parts[3]),
                }, ""
            return None, "Формат: Название|фраза в лоте|Vex ID|кол-во"
        if line.endswith("-"):
            return None, "Для комбо добавьте строки услуг после первой строки с «-»"
        svc = _parse_boost_service_line(line)
        if svc and svc.get("label"):
            kw = svc["label"].lower()
            return {
                "label": svc["label"],
                "keyword": kw,
                "service_id": svc["service_id"],
                "quantity": svc["quantity"],
            }, ""
        return None, "Формат: Название|фраза|Vex ID|кол-во  или  название id кол-во"

    label, keyword, header_combo = _parse_boost_header_line(lines[0])
    services = []
    for ln in lines[1:]:
        svc = _parse_boost_service_line(ln)
        if not svc:
            return None, f"Неверная строка услуги: «{ln}». Формат: название id кол-во"
        services.append(svc)

    if len(services) < 2:
        return None, "Комбо должно содержать минимум 2 услуги (строки после заголовка)"

    if not keyword:
        return None, "Укажите фразу в лоте PlayerOK в первой строке"

    return {
        "label": label or keyword,
        "keyword": keyword,
        "combo": True,
        "services": services,
    }, ""


def _validate_single_service(entry: dict) -> Optional[str]:
    if not entry.get("service_id"):
        return "нет service_id"
    if not entry.get("keyword"):
        return "нет keyword"
    try:
        int(entry["service_id"])
        int(entry.get("quantity", 1))
    except (TypeError, ValueError):
        return "service_id и quantity должны быть числами"
    return None


def _validate_boost_entry(entry: dict) -> Optional[str]:
    if not isinstance(entry, dict):
        return "Каждая услуга должна быть объектом"
    if entry.get("combo") or entry.get("services"):
        if not entry.get("keyword"):
            return "У комбо нет keyword (фраза в названии лота)"
        services = entry.get("services") or entry.get("items") or []
        if len(services) < 2:
            return "Комбо должно содержать минimum 2 услуги"
        for i, sub in enumerate(services):
            if not sub.get("service_id"):
                return f"Комбо, услуга #{i+1}: нет service_id"
            try:
                int(sub["service_id"])
                int(sub.get("quantity", 1))
            except (TypeError, ValueError):
                return f"Комбо, услуга #{i+1}: service_id/qty должны быть числами"
        return None
    return _validate_single_service(entry)


def parse_boost_import(raw: Any) -> tuple:
    """Разобрать загруженный JSON в секцию «накрутка»."""
    if not isinstance(raw, dict):
        return None, "JSON должен быть объектом"

    if "накрутка" in raw:
        data = raw["накрутка"]
    elif raw and all(isinstance(v, (dict, list)) for v in raw.values()):
        data = raw
    else:
        return None, "В файле нужна секция «накрутка» или объект с услугами"

    if not isinstance(data, dict):
        return None, "«накрутка» должна быть объектом"

    count = 0
    for entry in data.values():
        if isinstance(entry, list):
            for item in entry:
                err = _validate_boost_entry(item)
                if err:
                    return None, err
                count += 1
        elif isinstance(entry, dict):
            err = _validate_boost_entry(entry)
            if err:
                return None, err
            if entry.get("combo") or entry.get("services"):
                count += 1
            else:
                count += 1
        else:
            return None, "Неверный формат услуги в конфиге"

    if count == 0:
        return None, "Нет ни одной услуги накрутки"
    return data, ""
