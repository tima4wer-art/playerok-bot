#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Тарифы и проверка подписки."""

from datetime import datetime, timedelta
from typing import Dict, Optional

from env_config import EnvConfig

PLANS: Dict[str, Dict] = {
    "3d": {"days": 3, "price": 50, "label": "3 дня", "emoji": "⚡"},
    "7d": {"days": 7, "price": 150, "label": "7 дней", "emoji": "🔥"},
    "1m": {"days": 30, "price": 250, "label": "1 месяц", "emoji": "💎"},
    "1y": {"days": 365, "price": 350, "label": "1 год", "emoji": "👑"},
}

TRIAL_DAYS = 5
REFERRAL_BONUS_DAYS = 5
CHANNEL_URL = "https://t.me/plrkbotnews"


def format_plans_text() -> str:
    lines = ["💳 <b>Тарифы PLRK Bot</b>\n"]
    for pid, p in PLANS.items():
        lines.append(f"{p['emoji']} <b>{p['label']}</b> — {p['price']} ₽")
    lines += [
        "",
        f"🎁 <b>Бонус:</b> +{TRIAL_DAYS} дней бесплатно",
        f"при подписке на канал {EnvConfig.news_channel}",
        f"👥 <b>Рефералы:</b> +{REFERRAL_BONUS_DAYS} дней за друга с подпиской на канал",
        "",
        "💎 Оплата через @CryptoBot (криптовалюта).",
        "🔒 Ваши ключи хранятся в зашифрованном виде.",
        "👤 Каждый пользователь — отдельный изолированный аккаунт.",
    ]
    return "\n".join(lines)


def subscription_status_text(until: Optional[str]) -> str:
    if not until:
        return "❌ Подписка не активна"
    try:
        dt = datetime.fromisoformat(until)
    except ValueError:
        return "❌ Подписка не активна"
    if dt <= datetime.utcnow():
        return "⏰ Подписка истекла"
    left = dt - datetime.utcnow()
    days = left.days
    hours = left.seconds // 3600
    if days > 0:
        return f"✅ Активна до {dt.strftime('%d.%m.%Y %H:%M')} ({days} дн.)"
    return f"✅ Активна до {dt.strftime('%d.%m.%Y %H:%M')} ({hours} ч.)"


def extend_subscription(current_until: Optional[str], days: int) -> str:
    now = datetime.utcnow()
    start = now
    if current_until:
        try:
            cur = datetime.fromisoformat(current_until)
            if cur > now:
                start = cur
        except ValueError:
            pass
    new_until = start + timedelta(days=days)
    return new_until.isoformat(timespec="seconds")
