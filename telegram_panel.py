#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLRK Bot — мультитenant Telegram-панель с подписками.
"""

import asyncio
import html
import json
import logging
import queue
import re
from datetime import datetime
from typing import Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import BadRequest, NetworkError, TimedOut
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

from auth_utils import is_cookies_valid, is_token_valid

from cryptopay_api import CryptoPayAPI
from bot_registry import BotRegistry
from config_manager import ConfigManager, parse_boost_import
from env_config import EnvConfig
from order_database import OrderDatabase
from subscription import (
    CHANNEL_URL,
    PLANS,
    REFERRAL_BONUS_DAYS,
    TRIAL_DAYS,
    format_plans_text,
    subscription_status_text,
)
from proxy_utils import (
    check_proxy_working,
    format_proxy_hint,
    is_proxy_valid,
    is_proxy_working,
    mask_proxy,
    normalize_proxy_input,
    proxy_to_url,
)
from user_database import UserDatabase

# ─── Тексты ──────────────────────────────────────────────────

WELCOME = (
    "✨ <b>Добро пожаловать в PLRK Bot</b>\n\n"
    "🤖 Автоматизация <b>PlayerOK</b> + <b>Vexboost</b>\n\n"
    "⚡️ Заказы → ссылка → накрутка → подтверждение\n"
    "♻️ Refill и номер заказа для клиентов\n"
    "👥 Рефералы — +5 дней за друга с подпиской на канал\n\n"
    "📢 Новости: "
    f'<a href="{CHANNEL_URL}">@plrkbotnews</a>\n\n'
    "👇 Выберите тариф или пробный доступ"
)

HELP_TEXTS = {
    "main": (
        "🎛 <b>Как пользоваться</b>\n\n"
        "1️⃣ Cookies (Header String) + User-Agent + прокси или VPN\n"
        "2️⃣ Vexboost API и услуги накрутки в 🚀 Накрутке\n"
        "3️⃣ Запустите бота — он обработает заказы автоматически\n\n"
        "🛡 VPN — без прокси, если VPN включён на ПК\n"
        "🌐 Прокси — формат user:pass@ip:port (как Playerok Universal)"
    ),
    "messages": (
        "✉️ <b>Тексты покупателям</b>\n\n"
        "Переменные: {service}, {quantity}, {buyer}, "
        "{order_id}, {refill_command}"
    ),
}

MSG_LABELS = {
    "welcome": "👋 Приветствие",
    "accepted": "✅ Принятие",
    "completed": "🎊 Завершение",
}


def esc(text: str) -> str:
    return html.escape(str(text))


def _sync_global_connection_mode(mode: str) -> None:
    """Синхронизировать режим VPN/прокси в config.json (Telegram API читает его при старте)."""
    try:
        from pathlib import Path
        if Path("config.json").exists():
            gcm = ConfigManager("config.json")
            gcm.set("settings", "connection_mode", value=mode)
    except Exception:
        pass


def _make_telegram_httpx_request(proxy_url: str = "") -> HTTPXRequest:
    kwargs = {
        "connect_timeout": 30.0,
        "read_timeout": 30.0,
        "write_timeout": 30.0,
        "pool_timeout": 30.0,
    }
    if proxy_url:
        kwargs["proxy"] = proxy_url
    return HTTPXRequest(**kwargs)


def _resolve_telegram_proxy_url(*, force_direct: bool = False) -> str:
    if force_direct:
        return ""
    try:
        cm = ConfigManager("config.json")
        raw = cm.resolve_telegram_proxy()
        if not raw:
            if cm.get_connection_mode() == "vpn":
                print("🛡 Telegram API: прямое соединение (режим VPN)")
            return ""
        if is_proxy_working(raw, "https://api.telegram.org/", timeout=10):
            print(f"🌐 Telegram API через прокси: {mask_proxy(raw)}")
            return proxy_to_url(raw)
        print("⚠️ Telegram-прокси недоступен (таймаут или ошибка)")
        print("   Подключение к Telegram API напрямую (VPN/интернет).")
    except Exception as exc:
        print(f"⚠️ Ошибка проверки Telegram-прокси: {exc}")
    return ""


def kb_welcome() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("🎁 Пробный период (+5 дней)", callback_data="sub:trial")],
    ]
    for pid, p in PLANS.items():
        rows.append([
            InlineKeyboardButton(
                f"{p['emoji']} {p['label']} — {p['price']} ₽",
                callback_data=f"sub:buy:{pid}",
            )
        ])
    rows.append([
        InlineKeyboardButton("📢 Наш канал", url=CHANNEL_URL),
    ])
    return InlineKeyboardMarkup(rows)


def kb_crypto_pay(plan_id: str, pay_url: str, payment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 Оплатить через Crypto Bot", url=pay_url)],
        [InlineKeyboardButton("🔄 Проверить оплату", callback_data=f"sub:check:{payment_id}")],
        [InlineKeyboardButton("◀️ Тарифы", callback_data="sub:menu")],
    ])


def _connection_ready(cm: ConfigManager) -> bool:
    if cm.get_connection_mode() == "vpn":
        return True
    return any(is_proxy_valid(p) for p in cm.get_playerok_proxies())


def _has_proxy(cm: ConfigManager) -> bool:
    return _connection_ready(cm)


def format_connection_mode_text(cm: ConfigManager) -> str:
    mode = cm.get_connection_mode()
    if mode == "vpn":
        return (
            "🛡 <b>Режим: VPN</b>\n\n"
            "PlayerOK подключается напрямую через системный VPN.\n"
            "Прокси не нужен — включите VPN на этом ПК/сервере."
        )
    proxies = cm.get_playerok_proxies()
    lines = [
        "🌐 <b>Proxy для PlayerOK</b> <b>(режим прокси)</b>\n",
        f"Формат: <code>{format_proxy_hint()}</code>\n",
        "Можно отправить несколько прокси — по одному на строку.\n",
    ]
    if not proxies:
        lines.append("<i>Список пуст — добавьте хотя бы один прокси.</i>")
    else:
        lines.append(f"<b>Сохранено: {len(proxies)}</b>")
        for i, proxy in enumerate(proxies, 1):
            lines.append(f"{i}. <code>{esc(mask_proxy(proxy))}</code>")
    lines.append("\n<i>Бот перебирает прокси по порядку, пока не подключится.</i>")
    return "\n".join(lines)


def format_proxy_list_text(cm: ConfigManager) -> str:
    return format_connection_mode_text(cm)


def kb_proxy_list(cm: ConfigManager) -> InlineKeyboardMarkup:
    mode = cm.get_connection_mode()
    rows = []
    if mode == "vpn":
        rows.append([InlineKeyboardButton("🔀 Переключить на прокси", callback_data="conn:proxy")])
    else:
        rows.append([InlineKeyboardButton("🛡 Переключить на VPN", callback_data="conn:vpn")])
    proxies = cm.get_playerok_proxies()
    for i, proxy in enumerate(proxies):
        rows.append([
            InlineKeyboardButton(
                f"🗑 {i + 1}. {mask_proxy(proxy)[:36]}",
                callback_data=f"proxy:del:{i}",
            )
        ])
    if mode != "vpn":
        rows.append([InlineKeyboardButton("➕ Добавить", callback_data="proxy:add")])
        if proxies:
            rows.append([InlineKeyboardButton("🔍 Проверить все", callback_data="proxy:test")])
    rows.append([InlineKeyboardButton("◀️ Настройки", callback_data="settings:menu")])
    return InlineKeyboardMarkup(rows)


BOOST_WIZARD_PROMPTS = {
    "label": "📝 <b>Название на PlayerOK</b>\n\nКак называется товар/лот",
    "keyword": "🔑 <b>Фраза в лоте</b>\n\nКлючевое слово для поиска в названии заказа",
    "service_label": "📋 <b>Название услуги на Vex</b>",
    "service_id": "🔢 <b>Vex ID</b>\n\nЧисловой ID услуги на Vexboost",
    "quantity": "📊 <b>Количество</b>\n\nСколько заказывать",
}


def kb_boost_add_type() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Одиночная", callback_data="boost:type:single")],
        [InlineKeyboardButton("🎁 Комбо", callback_data="boost:type:combo")],
        [InlineKeyboardButton("◀️ Назад", callback_data="set:boost")],
    ])


def kb_boost_combo_actions(service_count: int) -> InlineKeyboardMarkup:
    rows = []
    if service_count >= 2:
        rows.append([InlineKeyboardButton("✅ Сохранить комбо", callback_data="boost:combo:save")])
    rows.append([InlineKeyboardButton("➕ Ещё услуга", callback_data="boost:combo:more")])
    rows.append([InlineKeyboardButton("❌ Отмена", callback_data="set:boost")])
    return InlineKeyboardMarkup(rows)


def kb_main(running: bool) -> InlineKeyboardMarkup:
    start_stop = (
        InlineKeyboardButton("⏹ Стоп", callback_data="bot:stop")
        if running
        else InlineKeyboardButton("▶️ Старт", callback_data="bot:start")
    )
    rows = [
        [start_stop, InlineKeyboardButton("📊 Статус", callback_data="status")],
        [
            InlineKeyboardButton("💰 Баланс", callback_data="balance"),
            InlineKeyboardButton("📦 Заказы", callback_data="orders:menu"),
        ],
        [
            InlineKeyboardButton("🚀 Накрутка", callback_data="set:boost"),
            InlineKeyboardButton("✉️ Тексты", callback_data="msg:menu"),
        ],
        [InlineKeyboardButton("⚙️ Настройки", callback_data="settings:menu")],
        [InlineKeyboardButton("👥 Рефералы", callback_data="ref:menu")],
        [
            InlineKeyboardButton("💳 Подписка", callback_data="sub:info"),
            InlineKeyboardButton("ℹ️ Помощь", callback_data="help:main"),
        ],
        [InlineKeyboardButton("🌐 Веб-панель", callback_data="web:panel")],
    ]
    return InlineKeyboardMarkup(rows)


def kb_back(target: str = "main") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Меню", callback_data=target)]])


def kb_settings(cm: ConfigManager) -> InlineKeyboardMarkup:
    s = cm.get("settings", default={})
    boost_count = len(cm.iter_boost_products())
    mode = cm.get_connection_mode()
    if mode == "vpn":
        conn_label = "🛡 VPN (без прокси)"
    else:
        proxy_count = len(cm.get_playerok_proxies())
        conn_label = f"🌐 Proxy ({proxy_count})" if proxy_count else "🌐 Proxy PlayerOK"
    ua_set = "✅" if cm.get_playerok_user_agent() else "—"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔑 PlayerOK JWT", callback_data="set:jwt")],
        [InlineKeyboardButton("🍪 Cookies (рекомендуется)", callback_data="set:cookies")],
        [InlineKeyboardButton(f"🎩 User-Agent {ua_set}", callback_data="set:user_agent")],
        [InlineKeyboardButton("🔑 Vexboost API", callback_data="set:vexboost")],
        [InlineKeyboardButton(f"🚀 Услуги ({boost_count})", callback_data="set:boost")],
        [InlineKeyboardButton("♻️ PlayerOK автоматизация", callback_data="pok:auto:menu")],
        [InlineKeyboardButton(conn_label, callback_data="set:proxy")],
        [InlineKeyboardButton("◀️ Меню", callback_data="main")],
    ])


def kb_playerok_automation(cm: ConfigManager) -> InlineKeyboardMarkup:
    restore = cm.get_auto_restore_items()
    bump = cm.get_auto_bump_items()
    complete = cm.get_auto_complete_deals()
    s = cm.get("settings", default={})
    sold = "✅" if restore.get("sold", True) else "❌"
    expired = "✅" if restore.get("expired") else "❌"
    restore_all = "✅" if restore.get("all", True) else "❌"
    bump_on = "✅" if bump.get("enabled") else "❌"
    complete_on = "✅" if complete.get("enabled") else "❌"
    confirm_goods = "✅" if s.get("auto_confirm_goods", True) else "❌"
    ask = "✅" if s.get("relist_ask_before") else "❌"
    priority = s.get("relist_priority", "free")
    priority_labels = {"free": "🆓", "promotion": "📈", "auto": "🔀"}
    inc = len(restore.get("included") or [])
    exc = len(restore.get("excluded") or [])
    deliv = len(cm.get_auto_deliveries())
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{sold} Проданные", callback_data="toggle:restore_sold")],
        [InlineKeyboardButton(f"{expired} Истёкшие", callback_data="toggle:auto_restore_expired")],
        [InlineKeyboardButton(f"{restore_all} Все товары", callback_data="toggle:auto_restore_all")],
        [InlineKeyboardButton(f"➕ Включённые ({inc})", callback_data="pok:restore:inc")],
        [InlineKeyboardButton(f"➖ Исключённые ({exc})", callback_data="pok:restore:exc")],
        [InlineKeyboardButton(f"{bump_on} Поднятие PREMIUM", callback_data="toggle:auto_bump")],
        [InlineKeyboardButton(f"{complete_on} Автоподтв. сделок", callback_data="toggle:auto_complete")],
        [InlineKeyboardButton(f"{confirm_goods} Автоподтв. товаров", callback_data="toggle:auto_confirm_goods")],
        [InlineKeyboardButton(f"📦 Автовыдача ({deliv})", callback_data="pok:deliv:menu")],
        [InlineKeyboardButton(f"Тип: {priority_labels.get(priority, '🆓')}", callback_data="toggle:relist_priority")],
        [InlineKeyboardButton(f"{ask} Спрашивать перед выставлением", callback_data="toggle:relist_ask_before")],
        [InlineKeyboardButton("◀️ Настройки", callback_data="settings:menu")],
    ])


def kb_restore_filters(cm: ConfigManager, *, excluded: bool) -> InlineKeyboardMarkup:
    restore = cm.get_auto_restore_items()
    key = "excluded" if excluded else "included"
    items = restore.get(key) or []
    rows = []
    for i, phrases in enumerate(items[:8]):
        label = ", ".join(phrases)[:30] if phrases else "?"
        rows.append([
            InlineKeyboardButton(f"🗑 {label}", callback_data=f"pok:restore:del:{key}:{i}"),
        ])
    rows.append([
        InlineKeyboardButton("➕ Добавить фразы", callback_data=f"pok:restore:add:{key}"),
    ])
    rows.append([InlineKeyboardButton("◀️ Назад", callback_data="pok:auto:menu")])
    return InlineKeyboardMarkup(rows)


def kb_deliveries(cm: ConfigManager) -> InlineKeyboardMarkup:
    deliveries = cm.get_auto_deliveries()
    rows = []
    for i, d in enumerate(deliveries[:6]):
        phrases = ", ".join(d.get("keyphrases") or [])[:25]
        kind = "📦" if d.get("piece") else "💬"
        rows.append([
            InlineKeyboardButton(f"{kind} {phrases}", callback_data=f"pok:deliv:view:{i}"),
            InlineKeyboardButton("🗑", callback_data=f"pok:deliv:del:{i}"),
        ])
    rows.append([InlineKeyboardButton("➕ Добавить выдачу", callback_data="pok:deliv:add")])
    rows.append([InlineKeyboardButton("◀️ Назад", callback_data="pok:auto:menu")])
    return InlineKeyboardMarkup(rows)


def kb_from_rows(rows: list) -> InlineKeyboardMarkup:
    buttons = []
    for row in rows:
        btn_row = []
        for cell in row:
            if isinstance(cell, dict):
                btn_row.append(
                    InlineKeyboardButton(cell["text"], callback_data=cell["callback_data"])
                )
            else:
                text, data = cell
                btn_row.append(InlineKeyboardButton(text, callback_data=data))
        buttons.append(btn_row)
    return InlineKeyboardMarkup(buttons)


def kb_messages_user() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(MSG_LABELS["welcome"], callback_data="msg:edit:welcome")],
        [InlineKeyboardButton(MSG_LABELS["accepted"], callback_data="msg:edit:accepted")],
        [InlineKeyboardButton(MSG_LABELS["completed"], callback_data="msg:edit:completed")],
        [InlineKeyboardButton("◀️ Меню", callback_data="main")],
    ])


def kb_boost_products(cm: ConfigManager) -> InlineKeyboardMarkup:
    rows = []
    for entry in cm.iter_boost_products():
        key = entry["config_key"]
        label = entry.get("label", key)[:22]
        rows.append([InlineKeyboardButton(f"🗑 {label}", callback_data=f"boost:del:{key}")])
    rows.append([InlineKeyboardButton("➕ Добавить", callback_data="boost:add")])
    rows.append([InlineKeyboardButton("📎 Загрузить JSON", callback_data="boost:upload")])
    rows.append([InlineKeyboardButton("◀️ Меню", callback_data="main")])
    return InlineKeyboardMarkup(rows)


def kb_orders_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⏳ В очереди", callback_data="orders:active")],
        [InlineKeyboardButton("📋 История", callback_data="orders:list")],
        [InlineKeyboardButton("◀️ Меню", callback_data="main")],
    ])


def kb_order_detail(order_id: str) -> InlineKeyboardMarkup:
    oid = order_id[:36]
    rows = [
        [
            InlineKeyboardButton("❌ Отменить", callback_data=f"ord:cancel:{oid}"),
            InlineKeyboardButton("🗑 Удалить", callback_data=f"ord:del:{oid}"),
        ],
        [InlineKeyboardButton("✅ Завершить", callback_data=f"ord:done:{oid}")],
        [InlineKeyboardButton("◀️ Заказы", callback_data="orders:menu")],
    ]
    return InlineKeyboardMarkup(rows)


def kb_orders_list(orders: list) -> InlineKeyboardMarkup:
    rows = []
    for o in orders[:10]:
        oid = o["playerok_order_id"][:36]
        rows.append([
            InlineKeyboardButton(
                f"#{oid[:8]}… [{o.get('status', '?')[:3]}]",
                callback_data=f"ord:view:{oid}",
            )
        ])
    rows.append([InlineKeyboardButton("◀️ Заказы", callback_data="orders:menu")])
    return InlineKeyboardMarkup(rows)


def kb_message_edit(msg_type: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(f"Вариант {i}", callback_data=f"msg:preset:{msg_type}:{i}") for i in (1, 2, 3)]]
    rows.append([InlineKeyboardButton("✏️ Свой текст", callback_data=f"msg:custom:{msg_type}")])
    rows.append([InlineKeyboardButton("◀️ Тексты", callback_data="msg:menu")])
    return InlineKeyboardMarkup(rows)


class TelegramPanel:
    def __init__(self, user_db: UserDatabase, registry: BotRegistry):
        self.user_db = user_db
        self.registry = registry
        self._pending: dict[int, str] = {}
        self._proxy_pending: dict[int, str] = {}
        self._boost_wizard: dict[int, dict] = {}
        self._notify_queue: queue.Queue = queue.Queue()
        self._crypto = CryptoPayAPI.create(
            EnvConfig.cryptopay_token, EnvConfig.cryptopay_testnet
        )
        registry.set_global_notify(self._enqueue_notify)

    def _enqueue_notify(self, user_id: int, text: str, reply_markup: Optional[list] = None):
        self._notify_queue.put((user_id, text, reply_markup))

    def _mgr(self, user_id: int):
        return self.registry.get_manager(user_id)

    def _cm(self, user_id: int) -> ConfigManager:
        return self._mgr(user_id).cm

    def _odb(self, user_id: int) -> OrderDatabase:
        return OrderDatabase(self.user_db.orders_db_path(user_id))

    def _clear_boost_wizard(self, user_id: int):
        self._boost_wizard.pop(user_id, None)
        if self._pending.get(user_id) == "boost_wizard":
            self._pending.pop(user_id, None)

    def _start_boost_wizard(self, user_id: int, mode: str):
        self._boost_wizard[user_id] = {
            "mode": mode,
            "step": "label",
            "label": "",
            "keyword": "",
            "services": [],
            "current": {},
        }
        self._pending[user_id] = "boost_wizard"

    async def _ask_boost_wizard_step(self, update: Update, user_id: int):
        wizard = self._boost_wizard.get(user_id)
        if not wizard:
            return
        await self._reply(update, BOOST_WIZARD_PROMPTS[wizard["step"]], kb_back("set:boost"))

    async def _handle_boost_wizard_text(self, update: Update, user_id: int, text: str) -> bool:
        wizard = self._boost_wizard.get(user_id)
        if not wizard:
            return False

        step = wizard["step"]
        mode = wizard["mode"]

        if step == "label":
            wizard["label"] = text
            wizard["step"] = "keyword"
            await self._ask_boost_wizard_step(update, user_id)
            return True
        if step == "keyword":
            wizard["keyword"] = text.lower()
            wizard["step"] = "service_label"
            wizard["current"] = {}
            await self._ask_boost_wizard_step(update, user_id)
            return True
        if step == "service_label":
            wizard["current"]["label"] = text
            wizard["step"] = "service_id"
            await self._reply(update, BOOST_WIZARD_PROMPTS["service_id"], kb_back("set:boost"))
            return True
        if step == "service_id":
            if not text.isdigit():
                await update.message.reply_text("❌ Vex ID должен быть числом")
                return True
            wizard["current"]["service_id"] = int(text)
            wizard["step"] = "quantity"
            await self._reply(update, BOOST_WIZARD_PROMPTS["quantity"], kb_back("set:boost"))
            return True
        if step == "quantity":
            if not text.isdigit() or int(text) <= 0:
                await update.message.reply_text("❌ Количество должно быть положительным числом")
                return True
            wizard["current"]["quantity"] = int(text)
            svc = dict(wizard["current"])
            mgr = self._mgr(user_id)
            cm = self._cm(user_id)
            if mode == "single":
                ok, result = cm.add_boost_product(
                    wizard["label"], wizard["keyword"], svc["service_id"], svc["quantity"]
                )
                self._clear_boost_wizard(user_id)
                if not ok:
                    await update.message.reply_text(f"❌ {esc(result)}", parse_mode=ParseMode.HTML)
                    return True
                mgr.reload_config()
                await update.message.reply_text("✅ Услуга добавлена", reply_markup=kb_back("set:boost"))
                return True
            wizard["services"].append(svc)
            wizard["current"] = {}
            wizard["step"] = "service_label"
            count = len(wizard["services"])
            await self._reply(
                update,
                f"✅ Услуга {count} добавлена.\n\n{BOOST_WIZARD_PROMPTS['service_label']}",
                kb_boost_combo_actions(count),
            )
            return True
        return False

    def _subscribed(self, user_id: int) -> bool:
        return self.user_db.is_subscription_active(user_id)

    async def _is_channel_member(self, context, user_id: int) -> bool:
        try:
            member = await context.bot.get_chat_member(EnvConfig.news_channel, user_id)
            return member.status in (
                ChatMemberStatus.MEMBER,
                ChatMemberStatus.ADMINISTRATOR,
                ChatMemberStatus.OWNER,
            )
        except Exception:
            return False

    async def _try_complete_referral(self, context, referred_id: int) -> Optional[int]:
        if not self.user_db.get_pending_referral(referred_id):
            return None
        if not await self._is_channel_member(context, referred_id):
            return None
        referrer_id = self.user_db.complete_referral_reward(referred_id)
        if not referrer_id:
            return None
        referred = self.user_db.get_user(referred_id) or {}
        try:
            await context.bot.send_message(
                referrer_id,
                f"🎉 <b>+{REFERRAL_BONUS_DAYS} дней</b> за реферала!\n"
                f"👤 @{esc(referred.get('username') or referred.get('first_name') or referred_id)} "
                f"подписался на канал.",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        return referrer_id

    async def _create_crypto_payment(
        self, update: Update, user_id: int, plan_id: str
    ) -> None:
        plan = PLANS.get(plan_id)
        if not plan:
            return
        if not EnvConfig.cryptopay_token:
            await self._reply(
                update,
                "⚠️ Оплата через Crypto Bot временно недоступна.\n"
                "Администратор должен указать CRYPTOPAY_TOKEN.",
                kb_back("sub:menu"),
            )
            return
        payload = f"{user_id}:{plan_id}"
        invoice = await self._crypto.create_invoice_rub_async(
            amount=plan["price"],
            description=f"PLRK Bot — {plan['label']}",
            payload=payload,
        )
        if not invoice:
            err = self._crypto.last_error or "неизвестная ошибка"
            net = "testnet" if self._crypto.testnet else "mainnet"
            await self._reply(
                update,
                "❌ Не удалось создать счёт.\n\n"
                f"<code>{esc(err)}</code>\n"
                f"Сеть: <b>{net}</b>\n\n"
                "Проверьте CRYPTOPAY_TOKEN в .env и что токен взят из "
                "@CryptoBot (mainnet) или @CryptoTestnetBot (testnet).",
                kb_back("sub:menu"),
            )
            return
        invoice_id = invoice.get("invoice_id")
        pay_url = invoice.get("bot_invoice_url") or invoice.get("pay_url") or invoice.get("mini_app_invoice_url")
        if not pay_url:
            await self._reply(update, "❌ Не удалось получить ссылку на оплату.", kb_back("sub:menu"))
            return
        payment_id = self.user_db.create_payment(user_id, plan_id, plan["price"], invoice_id)
        text = (
            f"{plan['emoji']} <b>{plan['label']}</b> — <b>{plan['price']} ₽</b>\n\n"
            "💎 Оплата через @CryptoBot\n"
            "После оплаты подписка активируется автоматически."
        )
        await self._reply(update, text, kb_crypto_pay(plan_id, pay_url, payment_id))

    async def _check_crypto_payment(self, update: Update, context, user_id: int, payment_id: int) -> bool:
        pay = self.user_db.get_payment(payment_id)
        if not pay or pay["telegram_id"] != user_id:
            await update.callback_query.answer("Платёж не найден", show_alert=True)
            return False
        if pay["status"] == "approved":
            await update.callback_query.answer("Уже оплачено", show_alert=True)
            return True
        invoice_id = pay.get("crypto_invoice_id")
        if not invoice_id:
            await update.callback_query.answer("Счёт не найден", show_alert=True)
            return False
        invoice = await self._crypto.get_invoice_async(int(invoice_id))
        if not invoice or invoice.get("status") != "paid":
            await update.callback_query.answer("Оплата пока не поступила", show_alert=True)
            return False
        uid = self.user_db.approve_crypto_payment(payment_id)
        if uid:
            plan = PLANS.get(pay["plan_id"], {})
            days = plan.get("days", 0)
            try:
                await context.bot.send_message(uid, f"✅ Подписка активирована! (+{days} дн.)")
            except Exception:
                pass
            await update.callback_query.answer("Оплата получена!", show_alert=True)
            if not self._subscribed(user_id):
                await self._show_welcome(update, update.effective_user)
            else:
                await self._show_main(update, user_id)
            return True
        await update.callback_query.answer("Ошибка активации", show_alert=True)
        return False

    async def _reply(self, update: Update, text: str, keyboard: Optional[InlineKeyboardMarkup] = None):
        if update.callback_query:
            await update.callback_query.answer()
            try:
                await update.callback_query.edit_message_text(
                    text, reply_markup=keyboard, parse_mode=ParseMode.HTML, disable_web_page_preview=True
                )
            except BadRequest as e:
                if "message is not modified" not in str(e).lower():
                    raise
        elif update.message:
            await update.message.reply_text(
                text, reply_markup=keyboard, parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )

    async def _show_welcome(self, update: Update, user):
        self.user_db.ensure_user(user.id, user.username or "", user.first_name or "")
        await self._reply(update, WELCOME + "\n\n" + format_plans_text(), kb_welcome())

    async def _show_main(self, update: Update, user_id: int):
        mgr = self._mgr(user_id)
        running = mgr.is_running()
        user = self.user_db.get_user(user_id)
        sub = subscription_status_text(user.get("subscription_until") if user else None)
        icon = "🟢" if running else "🔴"
        creds = "✅" if self.user_db.user_has_credentials(user_id) else "⚠️ укажите ключи"
        proxy_count = len(self._cm(user_id).get_playerok_proxies())
        conn_mode = self._cm(user_id).get_connection_mode()
        if conn_mode == "vpn":
            proxy_status = "🛡 VPN"
        else:
            proxy_status = f"✅ {proxy_count} шт." if proxy_count else "⚠️ укажите прокси"
        text = (
            f"🎛 <b>PLRK Bot</b>\n"
            f"{icon} Автобот: <b>{'работает' if running else 'остановлен'}</b>\n"
            f"📋 {sub}\n"
            f"🔑 Настройки: {creds}\n"
            f"🌐 Подключение: {proxy_status}"
        )
        await self._reply(update, text, kb_main(running))

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        referred_by = None
        if context.args and context.args[0].startswith("ref_"):
            try:
                referred_by = int(context.args[0][4:])
            except ValueError:
                pass
        self.user_db.ensure_user(
            user.id, user.username or "", user.first_name or "", referred_by=referred_by
        )
        await self._try_complete_referral(context, user.id)
        if not self._subscribed(user.id):
            await self._show_welcome(update, user)
            return
        if not self.user_db.user_has_credentials(user.id):
            await self._reply(
                update,
                "🔧 <b>Настройка</b>\n\n"
                "Укажите JWT PlayerOK, Vexboost и HTTP-прокси в ⚙️ Настройках.",
                kb_main(False),
            )
            return
        await self._show_main(update, user.id)

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        user_id = update.effective_user.id
        try:
            await self._handle_callback(update, context, query.data, user_id)
        except Exception as e:
            await query.answer("Ошибка", show_alert=True)
            await query.message.reply_text(f"❌ {esc(str(e))}", parse_mode=ParseMode.HTML)

    async def _handle_callback(self, update: Update, context, data: str, user_id: int):
        # ── Подписка (доступно всем) ──
        if data == "sub:menu":
            await self._reply(update, format_plans_text(), kb_welcome())
            return
        if data == "sub:info":
            user = self.user_db.get_user(user_id)
            await self._reply(
                update,
                f"💳 <b>Ваша подписка</b>\n\n{subscription_status_text(user.get('subscription_until') if user else None)}",
                kb_welcome() if not self._subscribed(user_id) else kb_back(),
            )
            return
        if data == "sub:trial":
            await self._handle_trial(update, context, user_id)
            return
        if data.startswith("sub:buy:"):
            plan_id = data.split(":")[2]
            await self._create_crypto_payment(update, user_id, plan_id)
            return
        if data.startswith("sub:check:"):
            payment_id = int(data.split(":")[2])
            await self._check_crypto_payment(update, context, user_id, payment_id)
            return

        if not self._subscribed(user_id):
            await update.callback_query.answer("Нужна подписка", show_alert=True)
            await self._show_welcome(update, update.effective_user)
            return

        mgr = self._mgr(user_id)
        cm = self._cm(user_id)

        if data == "main":
            await self._show_main(update, user_id)
        elif data == "status":
            await self._reply(update, mgr.get_status_text(), kb_back())
        elif data == "bot:start":
            if not _connection_ready(cm):
                await self._reply(
                    update,
                    "❌ Укажите рабочий прокси или включите режим VPN\n"
                    "⚙️ Настройки → 🌐 Proxy / VPN\n\n"
                    f"Формат прокси: <code>{format_proxy_hint()}</code>",
                    kb_settings(cm),
                )
                return
            ok, msg = mgr.start()
            await self._reply(update, f"{'✅' if ok else '❌'} {esc(msg)}", kb_main(mgr.is_running()))
        elif data == "bot:stop":
            ok, msg = mgr.stop()
            await self._reply(update, f"{'✅' if ok else '❌'} {esc(msg)}", kb_main(mgr.is_running()))
        elif data == "balance":
            await update.callback_query.answer("Запрос...")
            ok, msg = await asyncio.to_thread(mgr.get_vexboost_balance)
            await self._reply(update, f"{'' if ok else '❌ '}{msg}", kb_back())
        elif data == "orders:menu":
            stats = self._odb(user_id).get_stats()
            await self._reply(
                update,
                f"📦 <b>Заказы</b>\n\n⏳ {stats['pending'] + stats['in_progress']} · "
                f"✅ {stats['completed']} · ❌ {stats.get('cancelled', 0)}",
                kb_orders_menu(),
            )
        elif data == "orders:active":
            orders = self._odb(user_id).get_active_orders(15)
            if not orders:
                await self._reply(update, "📭 Очередь пуста", kb_orders_menu())
                return
            lines = ["⏳ <b>В очереди</b>\n"]
            for o in orders:
                lines.append(f"• #{esc(o['playerok_order_id'][:10])}… · {esc(o['status'])}")
            await self._reply(update, "\n".join(lines), kb_orders_list(orders))
        elif data == "orders:list":
            orders = self._odb(user_id).get_all_orders(15)
            if not orders:
                await self._reply(update, "📭 Заказов нет", kb_orders_menu())
                return
            lines = ["📋 <b>История</b>\n"]
            for o in orders:
                lines.append(f"• #{esc(o['playerok_order_id'][:10])}… · {esc(o['status'])}")
            await self._reply(update, "\n".join(lines), kb_orders_list(orders))
        elif data.startswith("ord:view:"):
            oid = data.split(":", 2)[2]
            order = self._odb(user_id).get_order(oid)
            if not order:
                await update.callback_query.answer("Не найден", show_alert=True)
                return
            await self._reply(update, mgr.format_order_detail(order), kb_order_detail(oid))
        elif data.startswith("ord:cancel:"):
            oid = data.split(":", 2)[2]
            ok, msg = await asyncio.to_thread(mgr.admin_cancel_order, oid)
            await self._reply(update, f"{'✅' if ok else '❌'} {esc(msg)}", kb_order_detail(oid))
        elif data.startswith("ord:del:"):
            oid = data.split(":", 2)[2]
            ok, msg = await asyncio.to_thread(mgr.admin_delete_order, oid)
            await self._reply(update, f"{'✅' if ok else '❌'} {esc(msg)}", kb_orders_menu())
        elif data.startswith("ord:done:"):
            oid = data.split(":", 2)[2]
            ok, msg = await asyncio.to_thread(mgr.admin_complete_order, oid)
            await self._reply(update, f"{'✅' if ok else '❌'} {esc(msg)}", kb_order_detail(oid))
        elif data == "settings:menu":
            await self._reply(update, "⚙️ <b>Настройки</b>\n\nВаши ключи видите только вы.", kb_settings(cm))
        elif data == "pok:auto:menu":
            await self._reply(
                update,
                "♻️ <b>Авто-восстановление PlayerOK</b>\n\n"
                "• проданные и истёкшие лоты\n"
                "• поднятие PREMIUM\n"
                "• автоподтверждение сделок\n"
                "• авто-выдача по ключевым фразам",
                kb_playerok_automation(cm),
            )
        elif data == "pok:restore:inc":
            await self._reply(update, "➕ <b>Включённые для восстановления</b>", kb_restore_filters(cm, excluded=False))
        elif data == "pok:restore:exc":
            await self._reply(update, "➖ <b>Исключённые из восстановления</b>", kb_restore_filters(cm, excluded=True))
        elif data.startswith("pok:restore:add:"):
            kind = data.split(":")[-1]
            self._pending[user_id] = f"pok_restore_add:{kind}"
            await self._reply(
                update,
                "🔑 Введите ключевые фразы через запятую\n"
                "<i>Пример: подписчики instagram, tiktok mix</i>",
                kb_back("pok:auto:menu"),
            )
        elif data.startswith("pok:restore:del:"):
            parts = data.split(":")
            if len(parts) >= 5:
                kind, idx = parts[3], int(parts[4])
                cm.remove_filter_phrases("restore", idx, excluded=(kind == "excluded"))
                mgr.reload_config()
            await self._reply(update, "🗑 Удалено", kb_restore_filters(cm, excluded=parts[3] == "excluded" if len(parts) >= 5 else False))
        elif data == "pok:deliv:menu":
            await self._reply(update, "📦 <b>Автовыдача</b>\n\nПо ключевым фразам в названии лота.", kb_deliveries(cm))
        elif data == "pok:deliv:add":
            self._pending[user_id] = "pok_deliv_add"
            await self._reply(
                update,
                "📦 Формат одной строкой:\n"
                "<code>фраза1, фраза2 | товар1; товар2; товар3</code>\n\n"
                "Или сообщение:\n"
                "<code>фраза | msg: текст сообщения</code>",
                kb_back("pok:deliv:menu"),
            )
        elif data.startswith("pok:deliv:del:"):
            idx = int(data.split(":")[-1])
            deliveries = cm.get_auto_deliveries()
            if 0 <= idx < len(deliveries):
                deliveries.pop(idx)
                cm.set_auto_deliveries(deliveries)
                mgr.reload_config()
            await self._reply(update, "🗑 Выдача удалена", kb_deliveries(cm))
        elif data == "toggle:restore_sold":
            restore = cm.get_auto_restore_items()
            restore["sold"] = not restore.get("sold", True)
            cm.set("settings", "auto_restore_items", value=restore)
            mgr.reload_config()
            await self._reply(update, f"🛒 Проданные: {'✅' if restore['sold'] else '❌'}", kb_playerok_automation(cm))
        elif data == "toggle:auto_bump":
            bump = cm.get_auto_bump_items()
            bump["enabled"] = not bump.get("enabled")
            cm.set("settings", "auto_bump_items", value=bump)
            mgr.reload_config()
            await self._reply(update, f"⬆️ Поднятие: {'✅' if bump['enabled'] else '❌'}", kb_playerok_automation(cm))
        elif data == "toggle:auto_complete":
            complete = cm.get_auto_complete_deals()
            complete["enabled"] = not complete.get("enabled")
            cm.set("settings", "auto_complete_deals", value=complete)
            mgr.reload_config()
            await self._reply(update, f"✅ Автоподтв. сделок: {'✅' if complete['enabled'] else '❌'}", kb_playerok_automation(cm))
        elif data == "set:cookies":
            self._pending[user_id] = "cookies"
            cur_raw = cm.get("playerok_cookies", default="")
            if isinstance(cur_raw, dict):
                cur = f"dict ({len(cur_raw)} ключей)" if cur_raw else "не задан"
            else:
                cur = cm.mask_secret(cur_raw or "")
            await self._reply(
                update,
                "🍪 <b>Cookies PlayerOK</b> (необязательно)\n\n"
                f"Текущие: <code>{esc(cur)}</code>\n\n"
                "Обычно достаточно JWT — cookies нужны только если JWT не входит.\n"
                "Формат: <code>token=eyJ...</code> или полный Header String с token=...",
                kb_back("settings:menu"),
            )
        elif data == "set:jwt":
            self._pending[user_id] = "jwt"
            cur = cm.mask_secret(cm.get("playerok_jwt_token", default=""))
            await self._reply(
                update,
                f"🔑 <b>PlayerOK JWT</b>\n\nТекущий: <code>{esc(cur)}</code>\n\n"
                "Отправьте токен (eyJ...). На удалённом сервере также укажите прокси:\n"
                "<code>user:pass@ip:port</code>",
                kb_back("settings:menu"),
            )
        elif data == "set:vexboost":
            self._pending[user_id] = "vexboost"
            key = cm.mask_secret(cm.get("vexboost", "api_key", default=""))
            await self._reply(
                update,
                f"🔑 <b>Vexboost</b>\n\nКлюч: <code>{esc(key)}</code>\n\n"
                "Отправьте ключ или <code>ключ|url</code>",
                kb_back("settings:menu"),
            )
        elif data == "toggle:auto_restore_expired":
            restore = cm.get_auto_restore_items()
            restore["expired"] = not restore.get("expired")
            cm.set("settings", "auto_restore_items", value=restore)
            mgr.reload_config()
            await self._reply(update, f"♻️ Восст. истёкших: {'✅' if restore['expired'] else '❌'}", kb_playerok_automation(cm))
        elif data == "toggle:auto_restore_all":
            restore = cm.get_auto_restore_items()
            restore["all"] = not restore.get("all", True)
            cm.set("settings", "auto_restore_items", value=restore)
            mgr.reload_config()
            label = "все товары" if restore["all"] else "только included"
            await self._reply(update, f"📦 Восстанавливать: {label}", kb_playerok_automation(cm))
        elif data == "toggle:auto_confirm_goods":
            cur = cm.get("settings", "auto_confirm_goods", default=True)
            cm.set("settings", "auto_confirm_goods", value=not cur)
            mgr.reload_config()
            await self._reply(update, f"✅ Автоподтверждение товаров: {'✅' if not cur else '❌'}", kb_playerok_automation(cm))
        elif data == "toggle:relist_ask_before":
            cur = cm.get("settings", "relist_ask_before", default=False)
            cm.set("settings", "relist_ask_before", value=not cur)
            mgr.reload_config()
            await self._reply(update, f"❓ Спрашивать перед выставлением: {'✅' if not cur else '❌'}", kb_playerok_automation(cm))
        elif data == "toggle:relist_priority":
            order = ["free", "promotion", "auto"]
            cur = cm.get("settings", "relist_priority", default="free")
            nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "free"
            cm.set("settings", "relist_priority", value=nxt)
            mgr.reload_config()
            labels = {"free": "🆓 Бесплатно", "promotion": "📈 Продвижение", "auto": "🔀 Авто"}
            await self._reply(update, f"📋 Тип выставления: {labels[nxt]}", kb_playerok_automation(cm))
        elif data == "set:proxy":
            await self._reply(
                update,
                format_proxy_list_text(cm),
                kb_proxy_list(cm),
            )
        elif data == "conn:vpn":
            cm.set("settings", "connection_mode", value="vpn")
            _sync_global_connection_mode("vpn")
            mgr.reload_config()
            reconnect_note = ""
            if mgr.is_running():
                mgr.request_reconnect()
                reconnect_note = (
                    "\n\n♻️ Бот переподключится к PlayerOK <b>без прокси</b> "
                    "(убедитесь, что VPN включён на сервере)."
                )
            await self._reply(
                update,
                "🛡 <b>Режим VPN включён</b>\n\n"
                "PlayerOK подключается напрямую через системный VPN.\n"
                "HTTP-прокси для PlayerOK <b>не используются</b>."
                + reconnect_note,
                kb_proxy_list(cm),
            )
        elif data == "conn:proxy":
            cm.set("settings", "connection_mode", value="proxy")
            _sync_global_connection_mode("proxy")
            mgr.reload_config()
            reconnect_note = ""
            if mgr.is_running():
                mgr.request_reconnect()
                reconnect_note = "\n\n♻️ Бот переподключится с использованием прокси."
            await self._reply(
                update,
                "🌐 <b>Режим прокси включён</b>\n\n"
                f"Добавьте HTTP-прокси:\n<code>{format_proxy_hint()}</code>"
                + reconnect_note,
                kb_proxy_list(cm),
            )
        elif data == "set:user_agent":
            self._pending[user_id] = "user_agent"
            cur = cm.get_playerok_user_agent() or "не задан"
            await self._reply(
                update,
                "🎩 <b>User-Agent</b>\n\n"
                f"Текущий: <code>{esc(cur[:80])}{'…' if len(cur) > 80 else ''}</code>\n\n"
                "Скопируйте с https://whatmyuseragent.com\n"
                "Отправьте строку или <code>-</code> чтобы сбросить.",
                kb_back("settings:menu"),
            )
        elif data == "proxy:add":
            self._pending[user_id] = "proxy_add"
            await self._reply(
                update,
                "➕ <b>Добавить прокси</b>\n\n"
                f"Формат: <code>{format_proxy_hint()}</code>\n"
                "Несколько прокси — по одному на строку.\n\n"
                "/cancel — отмена",
                kb_back("set:proxy"),
            )
        elif data == "proxy:test":
            proxies = cm.get_playerok_proxies()
            if not proxies:
                await update.callback_query.answer("Список пуст", show_alert=True)
                return
            await update.callback_query.answer("Проверяю…")
            lines = ["🔍 <b>Проверка прокси</b>\n"]
            for i, proxy in enumerate(proxies, 1):
                ok, err = await asyncio.to_thread(check_proxy_working, proxy)
                mark = "✅" if ok else "❌"
                detail = "" if ok else f" — {esc(err[:120])}"
                lines.append(f"{mark} {i}. <code>{esc(mask_proxy(proxy))}</code>{detail}")
            await self._reply(update, "\n".join(lines), kb_proxy_list(cm))
        elif data.startswith("proxy:del:"):
            idx = int(data.split(":")[2])
            ok = cm.remove_playerok_proxy(idx)
            if ok:
                mgr.reload_config()
            await self._reply(
                update,
                format_proxy_list_text(cm),
                kb_proxy_list(cm),
            )
        elif data == "proxy:force":
            proxy = self._proxy_pending.pop(user_id, "")
            if not proxy:
                await update.callback_query.answer("Нечего сохранять", show_alert=True)
                return
            cm.add_playerok_proxy(proxy)
            mgr.reload_config()
            await self._reply(
                update,
                f"✅ Прокси сохранён без проверки:\n<code>{esc(mask_proxy(proxy))}</code>",
                kb_proxy_list(cm),
            )
        elif data.startswith("relist:"):
            parts = data.split(":", 2)
            if len(parts) < 3:
                await update.callback_query.answer("Ошибка", show_alert=True)
                return
            _, mode, oid = parts
            ok, msg = await asyncio.to_thread(self._mgr(user_id).execute_relist, oid, mode)
            await update.callback_query.answer("Готово" if ok else "Ошибка", show_alert=not ok)
            await self._reply(update, f"{'✅' if ok else '❌'} {esc(msg)}", kb_back())
        elif data == "set:boost":
            products = cm.iter_boost_products()
            lines = ["🚀 <b>Услуги накрутки</b>\n"]
            if products:
                for e in products:
                    lines.append(cm.format_boost_product_line(e["config_key"], e))
            else:
                lines.append("<i>Добавьте первую услугу ➕</i>")
            await self._reply(update, "\n".join(lines)[:4000], kb_boost_products(cm))
        elif data == "boost:add":
            await self._reply(update, "Выберите тип добавления:", kb_boost_add_type())
        elif data == "boost:type:single":
            self._start_boost_wizard(user_id, "single")
            await self._ask_boost_wizard_step(update, user_id)
        elif data == "boost:type:combo":
            self._start_boost_wizard(user_id, "combo")
            await self._ask_boost_wizard_step(update, user_id)
        elif data == "boost:combo:more":
            wizard = self._boost_wizard.get(user_id)
            if wizard and wizard.get("mode") == "combo":
                wizard["step"] = "service_label"
                wizard["current"] = {}
                self._pending[user_id] = "boost_wizard"
                await self._ask_boost_wizard_step(update, user_id)
        elif data == "boost:combo:save":
            wizard = self._boost_wizard.get(user_id)
            if not wizard or len(wizard.get("services", [])) < 2:
                await update.callback_query.answer("Нужно минимум 2 услуги", show_alert=True)
                return
            ok, result = cm.add_boost_combo(wizard["label"], wizard["keyword"], wizard["services"])
            self._clear_boost_wizard(user_id)
            if not ok:
                await self._reply(update, f"❌ {esc(result)}", kb_back("set:boost"))
                return
            mgr.reload_config()
            await self._reply(update, "✅ Комбо добавлено", kb_back("set:boost"))
        elif data == "boost:upload":
            self._pending[user_id] = "boost_upload"
            await self._reply(
                update,
                "📎 <b>Загрузка конфига накрутки</b>\n\n"
                "Отправьте файл <code>.json</code> с секцией <code>«накрутка»</code> "
                "(как в config.json).\n\n"
                "Текущий список услуг будет <b>заменён</b>.\n"
                "/cancel — отмена",
                kb_back("set:boost"),
            )
        elif data.startswith("boost:del:"):
            key = data.split(":", 2)[2]
            ok, msg = cm.remove_boost_product(key)
            if ok:
                mgr.reload_config()
            text = "🚀 Обновлено" if ok else f"❌ {esc(msg)}"
            await self._reply(update, text, kb_boost_products(cm))
        elif data == "msg:menu":
            await self._reply(update, HELP_TEXTS["messages"], kb_messages_user())
        elif data.startswith("msg:edit:"):
            msg_type = data.split(":")[2]
            preview = cm.get_message(msg_type, service="Услуга", quantity="100", buyer="клиент", order_id="123", refill_command="refil #123")
            await self._reply(update, f"<b>{MSG_LABELS.get(msg_type, msg_type)}</b>\n\n{esc(preview)}", kb_message_edit(msg_type))
        elif data.startswith("msg:preset:"):
            _, _, msg_type, num = data.split(":")
            cm.set("messages", msg_type, value={"mode": "preset", "preset": int(num), "custom": ""})
            mgr.reload_config()
            await update.callback_query.answer("✅")
            await self._reply(update, "✅ Сохранено", kb_message_edit(msg_type))
        elif data.startswith("msg:custom:"):
            msg_type = data.split(":")[2]
            self._pending[user_id] = f"msg:{msg_type}"
            await self._reply(update, "✏️ Отправьте текст\n/cancel — отмена", kb_back(f"msg:edit:{msg_type}"))
        elif data.startswith("help:"):
            await self._reply(update, HELP_TEXTS.get(data.split(":")[1], HELP_TEXTS["main"]), kb_back())
        elif data == "web:panel":
            web_token = self.user_db.get_or_create_web_token(user_id)
            host = EnvConfig.web_host
            port = EnvConfig.web_port
            url = f"http://{host}:{port}/app" if host not in ("0.0.0.0", "") else f"http://127.0.0.1:{port}/app"
            await self._reply(
                update,
                "🌐 <b>Веб-панель</b>\n\n"
                "Управляйте ботом с сайта — те же возможности, что в Telegram.\n\n"
                f"🔗 Сайт: <code>{esc(url)}</code>\n"
                f"🆔 Ваш ID: <code>{user_id}</code>\n"
                f"🔐 Токен входа: <code>{esc(web_token)}</code>\n\n"
                "<i>На сайте введите ID и токен для входа.</i>",
                kb_back(),
            )
        elif data == "ref:menu":
            me = await context.bot.get_me()
            link = self.user_db.get_referral_link(me.username or "plrkbot", user_id)
            rs = self.user_db.get_referral_stats(user_id)
            await self._reply(
                update,
                f"👥 <b>Реферальная программа</b>\n\n"
                f"Пригласите друга — получите <b>+{REFERRAL_BONUS_DAYS} дней</b>, "
                f"когда он подпишется на канал {EnvConfig.news_channel}.\n\n"
                f"🔗 Ваша ссылка:\n<code>{esc(link)}</code>\n\n"
                f"👤 Приглашено: {rs['count']}\n"
                f"🎁 Бонусных дней: {rs['bonus_days']}",
                InlineKeyboardMarkup([
                    [InlineKeyboardButton("📤 Поделиться", url=f"https://t.me/share/url?url={link}&text=PLRK Bot — автоматизация PlayerOK")],
                    [InlineKeyboardButton("◀️ Меню", callback_data="main")],
                ]),
            )
        else:
            await update.callback_query.answer()

    async def _handle_trial(self, update: Update, context, user_id: int):
        if not self.user_db.can_use_channel_trial(user_id):
            await update.callback_query.answer("Пробный период уже использован", show_alert=True)
            return
        channel = EnvConfig.news_channel
        try:
            member = await context.bot.get_chat_member(channel, user_id)
            if member.status not in (
                ChatMemberStatus.MEMBER,
                ChatMemberStatus.ADMINISTRATOR,
                ChatMemberStatus.OWNER,
            ):
                await self._reply(
                    update,
                    f"📢 Подпишитесь на канал и нажмите снова:\n{CHANNEL_URL}",
                    InlineKeyboardMarkup([
                        [InlineKeyboardButton("📢 Подписаться", url=CHANNEL_URL)],
                        [InlineKeyboardButton("🔄 Проверить", callback_data="sub:trial")],
                        [InlineKeyboardButton("◀️ Назад", callback_data="sub:menu")],
                    ]),
                )
                return
        except Exception:
            await self._reply(
                update,
                "⚠️ Не удалось проверить подписку.\n"
                "Добавьте бота админом в канал @plrkbotnews",
                kb_welcome(),
            )
            return
        self.user_db.grant_days(user_id, TRIAL_DAYS)
        self.user_db.mark_trial_used(user_id)
        await self._try_complete_referral(context, user_id)
        await self._reply(
            update,
            f"🎉 <b>+{TRIAL_DAYS} дней</b> активированы!\n\nНастройте ключи и HTTP-прокси в ⚙️ Настройках.",
            kb_main(False),
        )

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        text = (update.message.text or "").strip()

        if not self._subscribed(user_id):
            await update.message.reply_text("Сначала оформите подписку: /start")
            return

        if self._pending.get(user_id) == "boost_wizard":
            if await self._handle_boost_wizard_text(update, user_id, text):
                if user_id in self._boost_wizard:
                    self._pending[user_id] = "boost_wizard"
                else:
                    self._pending.pop(user_id, None)
                return

        action = self._pending.pop(user_id, None)
        if not action:
            await update.message.reply_text("Используйте /start", parse_mode=ParseMode.HTML)
            return

        mgr = self._mgr(user_id)
        cm = self._cm(user_id)

        if action == "cookies":
            if not is_cookies_valid(text):
                self._pending[user_id] = action
                await update.message.reply_text(
                    "❌ Неверный формат cookies. Нужен Header String с token=..."
                )
                return
            cm.set("playerok_cookies", value=text)
            from auth_utils import parse_cookie_string
            token = parse_cookie_string(text).get("token", "")
            if token and is_token_valid(token):
                cm.set("playerok_jwt_token", value=token)
            mgr.reload_config()
            await update.message.reply_text(
                "✅ Cookies сохранены",
                reply_markup=kb_back("settings:menu"),
            )
        elif action == "jwt":
            if not is_token_valid(text):
                self._pending[user_id] = action
                await update.message.reply_text("❌ Неверный JWT (ожидается eyJ...)")
                return
            cm.set("playerok_jwt_token", value=text)
            mgr.reload_config()
            await update.message.reply_text("✅ JWT сохранён", reply_markup=kb_back("settings:menu"))
        elif action == "vexboost":
            if "|" in text:
                key, url = text.split("|", 1)
                cm.set("vexboost", "api_key", value=key.strip())
                cm.set("vexboost", "api_url", value=url.strip())
            else:
                cm.set("vexboost", "api_key", value=text)
            mgr.reload_config()
            await update.message.reply_text("✅ Vexboost сохранён", reply_markup=kb_back("settings:menu"))
        elif action == "user_agent":
            from auth_utils import is_user_agent_valid
            if text == "-":
                cm.set("settings", "playerok_user_agent", value="")
            elif not is_user_agent_valid(text):
                self._pending[user_id] = action
                await update.message.reply_text("❌ Некорректный User-Agent")
                return
            else:
                cm.set("settings", "playerok_user_agent", value=text)
            mgr.reload_config()
            await update.message.reply_text("✅ User-Agent сохранён", reply_markup=kb_back("settings:menu"))
        elif action == "proxy_add":
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if not lines:
                self._pending[user_id] = action
                await update.message.reply_text(
                    f"❌ Введите хотя бы один прокси.\n\nФормат: {format_proxy_hint()}",
                    reply_markup=kb_back("set:proxy"),
                )
                return

            invalid = [ln for ln in lines if not is_proxy_valid(normalize_proxy_input(ln))]
            if invalid:
                self._pending[user_id] = action
                await update.message.reply_text(
                    "❌ Неверный формат:\n"
                    + "\n".join(f"• <code>{esc(ln[:80])}</code>" for ln in invalid[:5])
                    + f"\n\nФормат: {format_proxy_hint()}",
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb_back("set:proxy"),
                )
                return

            await update.message.reply_text("⏳ Проверяю прокси…")
            cm.set("settings", "connection_mode", value="proxy")

            added = []
            failed = []
            for raw in lines:
                proxy = normalize_proxy_input(raw)
                ok, err = await asyncio.to_thread(check_proxy_working, proxy)
                cm.add_playerok_proxy(proxy)
                if ok:
                    added.append(mask_proxy(proxy))
                else:
                    failed.append((proxy, err))

            if failed and not added:
                mgr.reload_config()
                await update.message.reply_text(
                    f"Saved {len(lines)} proxies. Probe did not confirm them, but the bot will still try the full list during PlayerOK login.",
                    reply_markup=kb_proxy_list(cm),
                )
                return

            if False and failed and not added:
                self._proxy_pending[user_id] = failed[0][0]
                err_text = esc(failed[0][1][:160])
                await update.message.reply_text(
                    "❌ Прокси не прошёл проверку подключения.\n"
                    f"Ошибка: {err_text}\n\n"
                    "Если прокси точно рабочий — сохраните без проверки кнопкой ниже.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("💾 Сохранить без проверки", callback_data="proxy:force")],
                        [InlineKeyboardButton("◀️ Назад", callback_data="set:proxy")],
                    ]),
                )
                return

            mgr.reload_config()
            parts = []
            if added:
                parts.append("✅ Добавлено и проверено:\n" + "\n".join(f"• {p}" for p in added))
            if failed:
                self._proxy_pending[user_id] = failed[0][0]
                parts.append(
                    "❌ Не прошли проверку:\n"
                    + "\n".join(f"• {mask_proxy(p)}" for p, _ in failed)
                )
            markup = kb_proxy_list(cm)
            if failed:
                markup = InlineKeyboardMarkup([
                    [InlineKeyboardButton("💾 Сохранить первый без проверки", callback_data="proxy:force")],
                    *kb_proxy_list(cm).inline_keyboard,
                ])
            self._proxy_pending.pop(user_id, None) if not failed else None
            await update.message.reply_text(
                "\n\n".join(parts) or "✅ Сохранено",
                reply_markup=markup,
            )
        elif action.startswith("pok_restore_add:"):
            kind = action.split(":")[-1]
            phrases = [p.strip() for p in text.split(",") if p.strip()]
            if not phrases:
                self._pending[user_id] = action
                await update.message.reply_text("❌ Введите хотя бы одну фразу")
                return
            cm.add_filter_phrases("restore", phrases, excluded=(kind == "excluded"))
            mgr.reload_config()
            await update.message.reply_text(
                f"✅ Добавлено: {', '.join(phrases)}",
                reply_markup=kb_back("pok:auto:menu"),
            )
        elif action == "pok_deliv_add":
            if "|" not in text:
                self._pending[user_id] = action
                await update.message.reply_text("❌ Формат: фразы | товары или msg: текст")
                return
            left, right = text.split("|", 1)
            keyphrases = [p.strip() for p in left.split(",") if p.strip()]
            if not keyphrases:
                self._pending[user_id] = action
                await update.message.reply_text("❌ Укажите ключевые фразы")
                return
            entry: dict = {"keyphrases": keyphrases}
            right = right.strip()
            if right.lower().startswith("msg:"):
                entry["piece"] = False
                entry["message"] = [right[4:].strip()]
            else:
                goods = [g.strip() for g in right.split(";") if g.strip()]
                entry["piece"] = True
                entry["goods"] = goods
            deliveries = cm.get_auto_deliveries()
            deliveries.append(entry)
            cm.set_auto_deliveries(deliveries)
            mgr.reload_config()
            await update.message.reply_text("✅ Автовыдача добавлена", reply_markup=kb_deliveries(cm))
        elif action.startswith("msg:"):
            msg_type = action.split(":")[1]
            cm.set("messages", msg_type, value={"mode": "custom", "preset": 1, "custom": text})
            mgr.reload_config()
            await update.message.reply_text("✅ Текст сохранён", reply_markup=kb_back("msg:menu"))

    async def on_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        return

    async def on_document(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        action = self._pending.get(user_id)
        if action != "boost_upload":
            return
        if not self._subscribed(user_id):
            await update.message.reply_text("Нужна подписка: /start")
            return

        doc = update.message.document
        if not doc.file_name.lower().endswith(".json"):
            await update.message.reply_text("❌ Нужен файл .json")
            return

        self._pending.pop(user_id, None)
        try:
            tg_file = await context.bot.get_file(doc.file_id)
            raw_bytes = await tg_file.download_as_bytearray()
            data = json.loads(raw_bytes.decode("utf-8"))
        except Exception as e:
            await update.message.reply_text(f"❌ Не удалось прочитать JSON: {esc(str(e))}", parse_mode=ParseMode.HTML)
            return

        boost_data, err = parse_boost_import(data)
        if err:
            await update.message.reply_text(f"❌ {esc(err)}", parse_mode=ParseMode.HTML)
            return

        mgr = self._mgr(user_id)
        cm = self._cm(user_id)
        cm.set("накрутка", value=boost_data)
        mgr.reload_config()
        count = len(cm.iter_boost_products())
        await update.message.reply_text(
            f"✅ Загружено <b>{count}</b> услуг накрутки",
            reply_markup=kb_back("set:boost"),
            parse_mode=ParseMode.HTML,
        )

    async def cmd_cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id
        self._pending.pop(uid, None)
        self._boost_wizard.pop(uid, None)
        if self._subscribed(uid):
            await update.message.reply_text("Отменено", reply_markup=kb_main(self._mgr(uid).is_running()))
        else:
            await update.message.reply_text("Отменено", reply_markup=kb_welcome())

    async def cmd_balance(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id
        if not self._subscribed(uid):
            await update.message.reply_text("Нужна подписка: /start")
            return
        ok, msg = await asyncio.to_thread(self._mgr(uid).get_vexboost_balance)
        await update.message.reply_text(f"{'' if ok else '❌ '}{msg}", parse_mode=ParseMode.HTML)

    def build_app(self, token: str, *, force_direct: bool = False) -> Application:
        builder = Application.builder().token(token)
        tg_proxy_url = _resolve_telegram_proxy_url(force_direct=force_direct)
        builder = builder.request(_make_telegram_httpx_request(tg_proxy_url))
        app = builder.build()

        async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
            err = context.error
            if isinstance(err, NetworkError):
                logging.getLogger("telegram").warning("Telegram NetworkError: %s", err)
                return
            logging.getLogger("telegram").exception("Unhandled Telegram error", exc_info=err)

        app.add_error_handler(error_handler)

        async def flush_notifications(context):
            while not self._notify_queue.empty():
                try:
                    item = self._notify_queue.get_nowait()
                except queue.Empty:
                    break
                reply_markup = None
                if len(item) == 3:
                    uid, text, reply_markup = item
                else:
                    uid, text = item
                try:
                    kwargs = {"parse_mode": ParseMode.HTML}
                    if reply_markup:
                        kwargs["reply_markup"] = kb_from_rows(reply_markup)
                    await context.bot.send_message(uid, text, **kwargs)
                except Exception:
                    pass

        app.job_queue.run_repeating(flush_notifications, interval=3, first=1)

        async def check_subscription_expiry(context):
            for u in self.user_db.get_users_expiring_within_hours(24):
                uid = u["telegram_id"]
                try:
                    until = datetime.fromisoformat(u["subscription_until"])
                    await context.bot.send_message(
                        uid,
                        f"⏰ <b>Подписка заканчивается</b>\n\n"
                        f"Дата: {until.strftime('%d.%m.%Y %H:%M')}\n"
                        f"Продлите в разделе 💳 Подписка.",
                        parse_mode=ParseMode.HTML,
                    )
                    self.user_db.mark_expiry_warned(uid)
                except Exception:
                    pass

        app.job_queue.run_repeating(check_subscription_expiry, interval=3600, first=60)

        async def poll_crypto_payments(context):
            if not EnvConfig.cryptopay_token:
                return
            for pay in self.user_db.get_pending_crypto_payments():
                invoice_id = pay.get("crypto_invoice_id")
                if not invoice_id:
                    continue
                invoice = await self._crypto.get_invoice_async(int(invoice_id))
                if not invoice or invoice.get("status") != "paid":
                    continue
                uid = self.user_db.approve_crypto_payment(pay["id"])
                if uid:
                    plan = PLANS.get(pay["plan_id"], {})
                    days = plan.get("days", 0)
                    try:
                        await context.bot.send_message(uid, f"✅ Подписка активирована! (+{days} дн.)")
                    except Exception:
                        pass

        app.job_queue.run_repeating(poll_crypto_payments, interval=30, first=15)

        app.add_handler(CommandHandler("start", self.cmd_start))
        app.add_handler(CommandHandler("menu", self.cmd_start))
        app.add_handler(CommandHandler("balance", self.cmd_balance))
        app.add_handler(CommandHandler("cancel", self.cmd_cancel))
        app.add_handler(CallbackQueryHandler(self.on_callback))
        app.add_handler(MessageHandler(filters.PHOTO, self.on_photo))
        app.add_handler(MessageHandler(filters.Document.ALL, self.on_document))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.on_text))
        return app


def run_telegram_panel():
    EnvConfig.load_from_config_json()
    EnvConfig.ensure_dirs()

    if not EnvConfig.bot_token:
        print("❌ Укажите telegram.bot_token в config.json")
        return

    user_db = UserDatabase()
    registry = BotRegistry(user_db)
    panel = TelegramPanel(user_db, registry)

    from web_panel import start_web_panel
    start_web_panel(user_db, registry)

    print("🤖 PLRK Bot запущен")
    print(f"🌐 Web-панель: http://{EnvConfig.web_host}:{EnvConfig.web_port}")
    try:
        app = panel.build_app(EnvConfig.bot_token)
        app.run_polling(drop_pending_updates=True)
    except (TimedOut, NetworkError) as exc:
        print(f"\n⚠️ Не удалось подключиться к Telegram API: {exc}")
        print("↻ Повтор без прокси (через VPN/интернет)...\n")
        app = panel.build_app(EnvConfig.bot_token, force_direct=True)
        app.run_polling(drop_pending_updates=True)
