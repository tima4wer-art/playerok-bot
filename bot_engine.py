#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import re
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from auth_utils import get_playerok_credentials_candidates, has_playerok_auth, resolve_playerok_credentials
from config_manager import ConfigManager
from order_database import OrderDatabase
from playerok_automation import PlayerokAutomation
from playerok_parser import PlayerokParser
from profit_calculator import ProfitCalculator
from vexboost_api import VexboostAPI


def refill_command(playerok_id: str) -> str:
    return f"refil #{playerok_id}"


def order_id_reply(playerok_id: str) -> str:
    return (
        f"📋 Номер вашего заказа:\n"
        f"{playerok_id}\n\n"
        f"♻️ Для дозаказа (если списались подписчики):\n"
        f"{refill_command(playerok_id)}"
    )


class AutomationBot:
    """Движок автоматизации PlayerOK + Vexboost."""

    def __init__(
        self,
        config_manager: ConfigManager,
        stop_event: threading.Event,
        reconnect_event: Optional[threading.Event] = None,
    ):
        self.cm = config_manager
        self.config = config_manager.config
        self.stop_event = stop_event
        self._reconnect_event = reconnect_event
        db_path = getattr(config_manager, "orders_db_path", None) or "orders.db"
        self.db = OrderDatabase(db_path=db_path)
        self.vex: Optional[VexboostAPI] = None
        self.playerok: Optional[PlayerokParser] = None
        self.automation: Optional[PlayerokAutomation] = None
        self._seen_chat_messages: Dict[str, str] = {}
        self._ignored_chats: set = set()
        self.on_notify: Optional[Callable[..., None]] = None
        self._slow_tick = 0
        self._connect_fingerprint = self.cm.get_connect_fingerprint()
        self._apply_config()

    def _apply_config(self):
        cfg = self.cm.config
        settings = cfg.get("settings", {})
        self.check_interval = settings.get("check_interval", 5)
        self.orders_poll_interval = settings.get(
            "orders_poll_interval", self.check_interval
        )
        self.status_check_interval = settings.get("status_check_interval", 30)
        self.auto_confirm_links = settings.get("auto_confirm_links", True)
        self.enable_chat_viewing = settings.get("enable_chat_viewing", False)
        self.auto_confirm_goods = settings.get("auto_confirm_goods", True)
        self.relist_priority = settings.get("relist_priority", "free")
        if self.relist_priority not in ("free", "promotion", "auto"):
            self.relist_priority = "free"
        self.relist_ask_before = settings.get("relist_ask_before", False)
        restore_cfg = self.cm.get_auto_restore_items()
        self.auto_restore_expired = restore_cfg.get("expired", False)
        self.auto_restore_sold = restore_cfg.get("sold", True)
        if self.automation:
            self.automation.reload_settings(
                relist_priority=self.relist_priority,
                relist_ask_before=self.relist_ask_before,
            )
        self.auto_review_thanks = settings.get("auto_review_thanks", True)
        self.refill_reminder_enabled = settings.get("refill_reminder_enabled", True)
        self.refill_reminder_days = int(settings.get("refill_reminder_days", 7) or 7)
        self.refill_reminder_max = int(settings.get("refill_reminder_max", 2) or 2)
        self.playerok_proxy = settings.get("playerok_proxy", "")
        self.playerok_proxies = self.cm.get_playerok_proxies()
        if self.playerok_proxies:
            self.playerok_proxy = self.playerok_proxies[0]
        self.muted_chat_ids = set(settings.get("muted_chat_ids") or [])
        self.console_log = settings.get("console_log", False)
        self.vex = VexboostAPI(
            cfg["vexboost"]["api_key"],
            cfg["vexboost"]["api_url"],
        )
        if self.vex:
            self.vex.quiet = not self.console_log

    def reload_config(self):
        self.cm.reload()
        self.config = self.cm.config
        self._apply_config()
        if self.playerok:
            self.playerok.quiet = not self.console_log
        new_fp = self.cm.get_connect_fingerprint()
        if self.playerok and new_fp != self._connect_fingerprint:
            self._connect_fingerprint = new_fp
            self._notify("🔁 Смена режима подключения — переподключение к PlayerOK…")
            if not self._reconnect_playerok():
                self._notify(
                    "❌ Не удалось переподключиться. "
                    "Проверьте VPN/прокси и перезапустите бота."
                )

    def _reconnect_playerok(self) -> bool:
        if self.playerok:
            try:
                self.playerok.close()
            except Exception:
                pass
            self.playerok = None
            self.automation = None
        ok = self.connect_playerok()
        return ok

    def connect_playerok(self) -> bool:
        try:
            auth_candidates = get_playerok_credentials_candidates(self.config)
            if not auth_candidates:
                self._notify("❌ Укажите JWT PlayerOK в настройках")
                return False

            proxies = self.cm.get_playerok_connect_proxies()
            if self.cm.uses_playerok_proxy() and not proxies:
                self._notify("❌ Укажите HTTP-прокси в настройках или включите режим VPN")
                return False

            user_agent = self.cm.get_playerok_user_agent()
            proxy_auth_pairs = [
                (cookies_dict, proxy)
                for cookies_dict in auth_candidates
                for proxy in proxies
            ]
            last_err = ""
            for cookies_dict, proxy in proxy_auth_pairs:
                try:
                    self.playerok = PlayerokParser(
                        cookies_dict=cookies_dict,
                        proxy=proxy,
                        user_agent=user_agent,
                    )
                    self.playerok.quiet = not self.console_log
                    self.automation = PlayerokAutomation(
                        self.cm,
                        self.playerok,
                        self._notify,
                        relist_priority=self.relist_priority,
                        relist_ask_before=self.relist_ask_before,
                        on_relisted=self._note_relist_fee,
                    )
                    if self.playerok.login_to_playerok():
                        self.playerok_proxy = proxy
                        if self.cm.uses_playerok_proxy() and proxy and len(proxies) > 1:
                            self._notify(f"🌐 PlayerOK: подключено через прокси {proxy.split('@')[-1]}")
                        elif not self.cm.uses_playerok_proxy():
                            self._notify("🛡 PlayerOK: подключено через VPN (без прокси)")
                        return True
                    last_err = self.playerok.last_error or "не удалось войти"
                except Exception as e:
                    last_err = str(e)

            self._notify(
                f"❌ Не удалось подключиться к PlayerOK"
                f"{'' if not self.cm.uses_playerok_proxy() else f' через {len(proxies)} прокси'}.\n"
                f"Последняя ошибка: {last_err or 'нет ответа'}"
            )
            return False
        except Exception as e:
            self._notify(f"❌ Ошибка подключения PlayerOK: {e}")
            return False

    def _notify(
        self,
        text: str,
        reply_markup: Optional[list] = None,
        *,
        console: Optional[bool] = None,
    ):
        if self.on_notify:
            try:
                self.on_notify(text, reply_markup)
            except TypeError:
                self.on_notify(text)
            except Exception:
                pass
        if console is None:
            console = self.console_log or any(
                x in text for x in ("❌", "⚠️", "📦", "🚀", "📌", "🎉", "🔗", "♻️", "🛒", "🟢")
            )
        if console:
            print(re.sub(r"<[^>]+>", "", text))

    def _should_restore(self, service_name: str) -> bool:
        return self.cm.should_restore_item(service_name)

    def _resolve_item_for_relist(self, playerok_id: str, order: Optional[Dict[str, Any]] = None) -> Tuple[Optional[str], Any]:
        order = order or self.db.get_order(playerok_id) or {}
        item_id = order.get("item_id")
        item_price = order.get("price")
        if not item_id and self.playerok:
            deal = self.playerok.get_deal(playerok_id)
            item = (deal.get("item") or {}) if deal else {}
            item_id = item.get("id")
            if item_price in (None, "", "N/A"):
                item_price = item.get("price")
        return item_id, item_price

    def _try_restore_on_paid(
        self,
        playerok_id: str,
        order: Dict[str, Any],
        *,
        for_goods: bool = False,
        for_boost: bool = False,
    ) -> bool:
        if not self.automation:
            return False

        def _pending():
            self.db.set_relist_pending(playerok_id, True)
            if self.relist_ask_before:
                self._notify(
                    f"🔄 <b>Перевыставить товар?</b>\n"
                    f"📦 {order.get('service', '?')}\n"
                    f"🆔 Заказ #{playerok_id[:8]}\n\n"
                    f"Выберите способ выставления:",
                    reply_markup=self._relist_keyboard(playerok_id),
                )

        ok = self.automation.restore_on_paid(
            playerok_id,
            order,
            for_goods=for_goods,
            for_boost=for_boost,
            on_pending=_pending,
        )
        if ok:
            self.db.set_relist_pending(playerok_id, False)
        return ok

    def _relist_keyboard(self, playerok_id: str) -> list:
        oid = playerok_id[:36]
        return [
            [
                {"text": "🆓 Бесплатно", "callback_data": f"relist:free:{oid}"},
                {"text": "📈 Продвижение", "callback_data": f"relist:promo:{oid}"},
            ],
            [{"text": "❌ Не выставлять", "callback_data": f"relist:skip:{oid}"}],
        ]

    def _retry_restore_after_confirm(self, playerok_id: str, service_name: str) -> bool:
        """Повтор восстановления после подтверждения сделки (отложенный SOLD)."""
        if not self.automation or not self.auto_restore_sold:
            return False
        if not self.cm.should_restore_item(service_name):
            return False

        item_id, item_price = self._resolve_item_for_relist(playerok_id)
        if not item_id:
            return False

        if self.relist_ask_before:
            self.db.set_relist_pending(playerok_id, True)
            self._notify(
                f"🔄 <b>Перевыставить товар?</b>\n"
                f"📦 {service_name}\n"
                f"🆔 Заказ #{playerok_id[:8]}\n\n"
                f"Выберите способ выставления:",
                reply_markup=self._relist_keyboard(playerok_id),
            )
            return False

        ok = self.automation.restore_item(
            item_id,
            service_name,
            item_price,
            deal_id=playerok_id,
        )
        if ok:
            self.db.set_relist_pending(playerok_id, False)
            self._note_relist_fee(playerok_id, self.relist_priority)
        return ok

    def _note_relist_fee(self, playerok_id: str, mode: str):
        order = self.db.get_order(playerok_id) or {}
        calc = ProfitCalculator(self.cm.config, self.vex, self.playerok, self.db)
        fee = calc._premium_fee(order, mode)
        if fee <= 0 and mode not in ("free", "skip"):
            fee = calc.estimate_premium_by_price(order)
        self.db.record_relist_fee(playerok_id, fee, mode)

    def _finalize_boost_sale(self, playerok_id: str):
        """Рассчитать и сохранить чистую прибыль после продажи накрутки."""
        order = self.db.get_order(playerok_id)
        if not order or order.get("order_type") != "boost":
            return
        if order.get("net_profit") is not None:
            return

        if not self.vex:
            cfg = self.cm.config.get("vexboost") or {}
            self.vex = VexboostAPI(cfg.get("api_key", ""), cfg.get("api_url", ""))

        boost = self.get_boost_for_order(order.get("service_name") or "", order)
        calc = ProfitCalculator(self.cm.config, self.vex, self.playerok, self.db)
        breakdown = calc.calculate(
            playerok_id, order, boost, relist_priority=self.relist_priority
        )
        self.db.record_profit(playerok_id, breakdown)
        self._notify(ProfitCalculator.format_notification(order, breakdown))

    def get_boost_match(self, service_name: str) -> Optional[Dict[str, Any]]:
        return self.cm.match_boost_product(service_name)

    def get_boost_for_order(
        self, service_name: str, db_order: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        if db_order and db_order.get("boost_config_key"):
            boost = self.cm.get_boost_product_by_key(db_order["boost_config_key"])
            if boost:
                return boost
        return self.get_boost_match(service_name)

    def order_refill_available(self, db_order: Optional[Dict[str, Any]]) -> bool:
        if not db_order:
            return True
        boost = self.get_boost_for_order(
            db_order.get("service_name") or "", db_order
        )
        if boost is None:
            return True
        return bool(boost.get("refill_available", True))

    def _refill_cmd_for_order(
        self, playerok_id: str, db_order: Optional[Dict[str, Any]] = None
    ) -> str:
        if db_order is None:
            db_order = self.db.get_order(playerok_id)
        if not self.order_refill_available(db_order):
            return ""
        return refill_command(playerok_id)

    def _parse_quantity(self, quantity_str: str) -> int:
        try:
            return int(str(quantity_str).split()[0])
        except (ValueError, IndexError):
            return 1

    def _send_to_deal_chat(self, deal_id: str, text: str):
        if not self.playerok:
            return
        deal = self.playerok.get_deal(deal_id)
        chat_id = (deal.get("chat") or {}).get("id") if deal else None
        if chat_id:
            self.playerok.send_chat_message(chat_id, text)

    def process_new_orders(self):
        if not self.playerok:
            return

        orders = self.playerok.get_new_orders()
        for order in orders:
            if self.stop_event.is_set():
                return

            playerok_id = order["id"]
            if self.db.get_order(playerok_id):
                continue

            service_name = order["service"]
            boost = self.get_boost_match(service_name)

            if boost:
                self._handle_boost_order(playerok_id, order, boost)
            else:
                self._handle_goods_order(playerok_id, order)

    def _handle_boost_order(
        self, playerok_id: str, order: Dict[str, Any], boost: Dict[str, Any]
    ):
        is_combo = bool(boost.get("combo"))
        if is_combo:
            services = boost.get("services") or []
            combo_preview = ", ".join(
                f"{s.get('label', '?')}×{s.get('quantity', '?')}" for s in services
            )
            self._notify(
                f"📌 <b>Комбо-накрутка</b> #{playerok_id}\n"
                f"👤 {order['seller']}\n"
                f"📦 {order['service']}\n"
                f"🔑 Фраза: «{boost['keyword']}»\n"
                f"🚀 {combo_preview}\n"
                f"💰 {order['price']}"
            )
            combo_services = [
                {
                    "label": s.get("label", ""),
                    "service_id": s["service_id"],
                    "quantity": s["quantity"],
                    "status": "pending",
                }
                for s in services
            ]
            self.db.add_order(
                playerok_id,
                order["seller"],
                order["service"],
                1,
                order["price"],
                order_type="boost",
                vexboost_quantity=sum(s["quantity"] for s in services),
                item_id=order.get("item_id"),
                status="pending",
                is_combo=True,
                combo_services=combo_services,
                boost_config_key=boost.get("config_key"),
            )
            chat_id = order.get("chat_id") or self.playerok.get_chat_id_for_deal(playerok_id)
            if self.automation:
                self.automation.process_auto_delivery(playerok_id, order["service"], chat_id)
            self.request_link(playerok_id, order, len(services), is_combo=True)
            self._try_restore_on_paid(playerok_id, order, for_boost=True)
            return

        vex_qty = boost["quantity"]
        self._notify(
            f"📌 <b>Накрутка</b> #{playerok_id}\n"
            f"👤 {order['seller']}\n"
            f"📦 {order['service']}\n"
            f"🔑 Фраза: «{boost['keyword']}»\n"
            f"🚀 Vexboost: ID {boost['service_id']} × {vex_qty}\n"
            f"💰 {order['price']}"
        )

        self.db.add_order(
            playerok_id,
            order["seller"],
            order["service"],
            1,
            order["price"],
            order_type="boost",
            vexboost_quantity=vex_qty,
            item_id=order.get("item_id"),
            status="pending",
            boost_config_key=boost.get("config_key"),
        )
        chat_id = order.get("chat_id") or self.playerok.get_chat_id_for_deal(playerok_id)
        if self.automation:
            self.automation.process_auto_delivery(playerok_id, order["service"], chat_id)
        self.request_link(playerok_id, order, vex_qty)
        self._try_restore_on_paid(playerok_id, order, for_boost=True)

    def _handle_goods_order(self, playerok_id: str, order: Dict[str, Any]):
        self._notify(
            f"🛒 <b>Обычный товар</b> #{playerok_id}\n"
            f"👤 {order['seller']}\n"
            f"📦 {order['service']}\n"
            f"💰 {order['price']}\n"
            f"ℹ️ Автовыдача + подтверждение"
        )

        self.db.add_order(
            playerok_id,
            order["seller"],
            order["service"],
            1,
            order["price"],
            order_type="goods",
            item_id=order.get("item_id"),
            status="goods",
        )

        chat_id = order.get("chat_id") or self.playerok.get_chat_id_for_deal(playerok_id)
        if self.automation:
            self.automation.process_auto_delivery(
                playerok_id, order["service"], chat_id
            )

        self._try_restore_on_paid(playerok_id, order, for_goods=True)

        item_sent = ""
        if self.playerok:
            item_sent = self.playerok.get_item_delivery_content(playerok_id)
        if not (item_sent or "").strip():
            item_sent = "✅ Заказ выполнен! Спасибо за покупку!"

        message = self.cm.get_message(
            "goods",
            service=order["service"],
            buyer=order.get("seller", ""),
            item_sent=item_sent,
            order_id=playerok_id,
        )
        chat_id = order.get("chat_id") or self.playerok.get_chat_id_for_deal(playerok_id)
        if chat_id and message:
            self.playerok.send_chat_message(chat_id, message)
        self.db.add_chat_message(playerok_id, message)

        if self.auto_confirm_goods:
            confirmed = self.playerok.confirm_order(playerok_id)
            if confirmed:
                self.db.mark_completed(playerok_id)
                self._notify(f"✅ Заказ #{playerok_id[:8]} подтверждён — товар отправлен")
                db_order = self.db.get_order(playerok_id) or {}
                if db_order.get("relist_pending"):
                    self._retry_restore_after_confirm(playerok_id, order["service"])
            else:
                err = self.playerok.last_error or "ошибка API"
                self._notify(f"⚠️ Не удалось подтвердить заказ #{playerok_id[:8]}: {err}")
        elif self.automation:
            complete_cfg = self.cm.get_auto_complete_deals()
            if complete_cfg.get("enabled"):
                self.automation.auto_complete_deal(playerok_id, order["service"])

    def request_link(
        self, playerok_id: str, order: Dict[str, Any], vex_quantity: int, *, is_combo: bool = False
    ):
        qty_label = f"{vex_quantity} услуг" if is_combo else vex_quantity
        message = self.cm.get_message(
            "welcome",
            service=order["service"],
            quantity=qty_label,
            buyer=order.get("seller", ""),
            order_id=playerok_id,
            refill_command=self._refill_cmd_for_order(playerok_id),
        )

        chat_id = order.get("chat_id") or self.playerok.get_chat_id_for_deal(playerok_id)
        if chat_id and self.playerok.send_chat_message(chat_id, message):
            self.db.add_chat_message(playerok_id, message)
            self.db.record_link_requested(playerok_id)
        else:
            self.db.add_chat_message(playerok_id, message)
            self.db.record_link_requested(playerok_id)

    def check_chat_for_link(self, playerok_id: str) -> Optional[str]:
        db_order = self.db.get_order(playerok_id)
        after_time = (db_order or {}).get("link_requested_at")
        if not after_time:
            return None

        chat_id = self.playerok.get_chat_id_for_deal(playerok_id)
        if not chat_id:
            deal = self.playerok.get_deal(playerok_id)
            if deal:
                chat_id = (deal.get("chat") or {}).get("id")
        if not chat_id:
            return None
        return self.playerok.find_buyer_link(chat_id, after_time=after_time)

    def create_vexboost_order(
        self, playerok_id: str, service_name: str, link: str
    ) -> Optional[int]:
        db_order = self.db.get_order(playerok_id)
        boost = self.get_boost_for_order(service_name, db_order)
        if not boost:
            self._notify(f"❌ Накрутка не найдена для: {service_name}")
            return None

        if boost.get("combo") or (db_order and db_order.get("is_combo")):
            return self._create_combo_vexboost_orders(playerok_id, link, boost, db_order)

        service_id = boost["service_id"]
        quantity = boost["quantity"]
        if db_order and db_order.get("vexboost_quantity"):
            quantity = db_order["vexboost_quantity"]

        result = self.vex.create_order(service_id, link, quantity)
        if result and "order" in result:
            vexboost_id = result["order"]
            self.db.update_order(playerok_id, vexboost_id, link, "in_progress")

            notify = self.cm.get_message(
                "accepted",
                order_id=playerok_id,
                refill_command=self._refill_cmd_for_order(playerok_id),
            )
            self.db.add_chat_message(playerok_id, notify)
            self._send_to_deal_chat(playerok_id, notify)
            self._notify(
                f"🚀 Накрутка запущена #{playerok_id[:8]}\n"
                f"Vexboost #{vexboost_id} · {link[:60]}"
            )
            return vexboost_id

        err = (result or {}).get("error", "не удалось создать заказ Vexboost")
        self._notify(f"⚠️ Vexboost ошибка #{playerok_id[:8]}: {err}")
        return None

    def _create_combo_vexboost_orders(
        self,
        playerok_id: str,
        link: str,
        boost: Dict[str, Any],
        db_order: Optional[Dict[str, Any]],
    ) -> Optional[int]:
        services = self.db.get_combo_services(db_order or {}) if db_order else []
        if not services:
            services = [
                {
                    "label": s.get("label", ""),
                    "service_id": s["service_id"],
                    "quantity": s["quantity"],
                    "status": "pending",
                }
                for s in (boost.get("services") or [])
            ]

        first_vex_id = None
        errors = []
        for svc in services:
            if svc.get("vexboost_order_id"):
                if first_vex_id is None:
                    first_vex_id = svc["vexboost_order_id"]
                continue
            result = self.vex.create_order(svc["service_id"], link, svc["quantity"])
            if result and result.get("order"):
                svc["vexboost_order_id"] = result["order"]
                svc["status"] = "in_progress"
                if first_vex_id is None:
                    first_vex_id = result["order"]
            else:
                err = (result or {}).get("error", "ошибка")
                errors.append(f"{svc.get('label', '?')}: {err}")
                svc["status"] = "error"

        self.db.update_combo_services(playerok_id, services)
        if first_vex_id:
            self.db.update_order(playerok_id, first_vex_id, link, "in_progress")
            notify = self.cm.get_message(
                "accepted",
                order_id=playerok_id,
                refill_command=self._refill_cmd_for_order(playerok_id),
            )
            self.db.add_chat_message(playerok_id, notify)
            self._send_to_deal_chat(playerok_id, notify)
            ok_count = sum(1 for s in services if s.get("vexboost_order_id"))
            self._notify(
                f"🚀 Комбо запущено #{playerok_id[:8]}\n"
                f"✅ {ok_count}/{len(services)} услуг · {link[:50]}"
            )
            if errors:
                self._notify(f"⚠️ Частичные ошибки: {'; '.join(errors[:3])}")
            return first_vex_id

        self._notify(f"⚠️ Комбо не создано #{playerok_id[:8]}: {'; '.join(errors[:3])}")
        return None

    def check_order_status(self, playerok_id: str):
        order = self.db.get_order(playerok_id)
        if not order:
            return

        if order.get("is_combo"):
            self._check_combo_order_status(playerok_id, order)
            return

        if not order.get("vexboost_order_id"):
            return

        status = self.vex.get_order_status(order["vexboost_order_id"])
        if not status:
            return

        if status["status"] == "Completed":
            if self.playerok.confirm_order(playerok_id):
                self.db.mark_completed(playerok_id)
                self._finalize_boost_sale(playerok_id)

                notify = self.cm.get_message(
                    "completed",
                    order_id=playerok_id,
                    refill_command=self._refill_cmd_for_order(playerok_id),
                )
                self.db.add_chat_message(playerok_id, notify)
                self._send_to_deal_chat(playerok_id, notify)

                self._notify(f"🎉 Заказ #{playerok_id} выполнен и подтверждён!")
                db_order = self.db.get_order(playerok_id) or {}
                if db_order.get("relist_pending"):
                    self._retry_restore_after_confirm(
                        playerok_id, order.get("service_name") or ""
                    )

    def _check_combo_order_status(self, playerok_id: str, order: Dict[str, Any]):
        services = self.db.get_combo_services(order)
        if not services:
            return

        all_done = True
        updated = False
        for svc in services:
            vex_id = svc.get("vexboost_order_id")
            if not vex_id:
                all_done = False
                continue
            if svc.get("status") == "Completed":
                continue
            st = self.vex.get_order_status(vex_id)
            if not st:
                all_done = False
                continue
            if st["status"] == "Completed":
                svc["status"] = "Completed"
                updated = True
            else:
                all_done = False

        if updated:
            self.db.update_combo_services(playerok_id, services)

        if all_done and self.playerok.confirm_order(playerok_id):
            self.db.mark_completed(playerok_id)
            self._finalize_boost_sale(playerok_id)
            notify = self.cm.get_message(
                "completed",
                order_id=playerok_id,
                refill_command=self._refill_cmd_for_order(playerok_id),
            )
            self.db.add_chat_message(playerok_id, notify)
            self._send_to_deal_chat(playerok_id, notify)
            self._notify(f"🎉 Комбо-заказ #{playerok_id} выполнен и подтверждён!")
            db_order = self.db.get_order(playerok_id) or {}
            if db_order.get("relist_pending"):
                self._retry_restore_after_confirm(
                    playerok_id, order.get("service_name") or ""
                )

    def process_review_events(self):
        """Авто-благодарность за отзыв 5★."""
        if not self.auto_review_thanks or not self.playerok:
            return

        for order in self.db.get_orders_for_review_check():
            if self.stop_event.is_set():
                return
            playerok_id = order["playerok_order_id"]
            testimonial = self.playerok.get_deal_testimonial(playerok_id)
            if not testimonial:
                continue

            rating = testimonial["rating"]
            self.db.record_review(playerok_id, rating, testimonial.get("text", ""))

            if rating >= 5:
                msg = self.cm.get_message(
                    "review_thanks",
                    order_id=playerok_id,
                    buyer=order.get("seller_name", ""),
                    rating=rating,
                )
                self._send_to_deal_chat(playerok_id, msg)
                self.db.add_chat_message(playerok_id, msg)
                self.db.mark_review_thanked(playerok_id)
                self._notify(
                    f"⭐ Благодарность за 5★ #{playerok_id[:8]}\n"
                    f"👤 {order.get('seller_name', '?')}"
                )
            elif rating >= 1:
                self.db.mark_review_thanked(playerok_id)

    def process_refill_reminders(self):
        """Напоминание о дозаказе — только для завершённой накрутки."""
        if not self.refill_reminder_enabled or not self.playerok:
            return

        for order in self.db.get_orders_for_refill_reminder(
            days_after=self.refill_reminder_days,
            max_reminders=self.refill_reminder_max,
        ):
            if self.stop_event.is_set():
                return
            if not self.order_refill_available(order):
                continue
            playerok_id = order["playerok_order_id"]
            msg = self.cm.get_message(
                "refill_reminder",
                order_id=playerok_id,
                refill_command=self._refill_cmd_for_order(playerok_id),
            )
            self._send_to_deal_chat(playerok_id, msg)
            self.db.add_chat_message(playerok_id, msg)
            self.db.record_refill_reminder(playerok_id)
            self._notify(
                f"♻️ Напоминание refill #{playerok_id[:8]}\n"
                f"👤 {order.get('seller_name', '?')}"
            )

    def monitor_chats(self):
        if not self.enable_chat_viewing or not self.playerok:
            return

        try:
            chats = self.playerok.get_chats(limit=15)
            for chat in chats:
                chat_id = chat.get("id")
                last = chat.get("lastMessage") or {}
                msg_id = str(last.get("id") or last.get("createdAt") or "")
                user = last.get("user") or {}

                if user.get("id") == self.playerok.user_id:
                    continue

                if chat_id in self._ignored_chats or chat_id in self.muted_chat_ids:
                    continue

                prev = self._seen_chat_messages.get(chat_id)
                if prev != msg_id and msg_id:
                    self._seen_chat_messages[chat_id] = msg_id
                    partner = "?"
                    for p in chat.get("participants") or []:
                        if p.get("id") != self.playerok.user_id:
                            partner = p.get("username", "?")
                            break
                    text = last.get("text", "—")
                    self._notify(
                        f"💬 <b>Новое сообщение</b> от @{partner}\n"
                        f"📝 {text[:300]}"
                    )
        except Exception as e:
            print(f"Ошибка мониторинга чатов: {e}")

    def process_refill_requests(self):
        if not self.playerok or not self.vex:
            return

        for order in self.db.get_completed_boost_orders():
            if self.stop_event.is_set():
                return

            playerok_id = order["playerok_order_id"]
            vex_id = order.get("vexboost_order_id")
            if not vex_id:
                continue

            chat_id = self.playerok.get_chat_id_for_deal(playerok_id)
            if not chat_id:
                continue

            msg_id = self.playerok.find_refill_request(
                chat_id, playerok_id, order.get("last_refill_msg_id")
            )
            if not msg_id:
                continue

            if not self.order_refill_available(order):
                self._send_to_deal_chat(
                    playerok_id,
                    "ℹ️ Для этой услуги дозаказ (refill) недоступен.",
                )
                self.db.record_refill(playerok_id, msg_id)
                continue

            if order.get("is_combo"):
                self._refill_combo_order(playerok_id, order, msg_id)
                continue

            result = self.vex.refill_order(int(vex_id))
            self.db.record_refill(playerok_id, msg_id)

            if result and not result.get("error"):
                reply = (
                    "♻️ Запрос на дозаказ принят! "
                    "Подписчики будут восстановлены в ближайшее время."
                )
                self._send_to_deal_chat(playerok_id, reply)
                self._notify(
                    f"♻️ Refill #{playerok_id} → Vexboost #{vex_id}\n"
                    f"👤 {order.get('seller_name', '?')}"
                )
            else:
                err = (result or {}).get("error", "неизвестная ошибка")
                self._send_to_deal_chat(
                    playerok_id,
                    f"⚠️ Не удалось оформить дозаказ: {err}. Напишите продавцу.",
                )
                self._notify(f"⚠️ Refill ошибка #{playerok_id}: {err}")

    def _refill_combo_order(self, playerok_id: str, order: Dict[str, Any], msg_id: str):
        services = self.db.get_combo_services(order)
        ok_any = False
        errors = []
        for svc in services:
            vex_id = svc.get("vexboost_order_id")
            if not vex_id:
                continue
            result = self.vex.refill_order(int(vex_id))
            if result and not result.get("error"):
                ok_any = True
            else:
                errors.append((result or {}).get("error", "?"))
        self.db.record_refill(playerok_id, msg_id)
        if ok_any:
            self._send_to_deal_chat(
                playerok_id,
                "♻️ Дозаказ по комбо принят! Услуги будут восстановлены.",
            )
            self._notify(f"♻️ Combo refill #{playerok_id}")
        else:
            err = errors[0] if errors else "ошибка"
            self._send_to_deal_chat(playerok_id, f"⚠️ Дозаказ не удался: {err}")

    def process_order_id_requests(self):
        if not self.playerok:
            return

        for order in self.db.get_orders_with_chats():
            if self.stop_event.is_set():
                return

            playerok_id = order["playerok_order_id"]
            chat_id = self.playerok.get_chat_id_for_deal(playerok_id)
            if not chat_id:
                continue

            msg_id = self.playerok.find_order_id_request(
                chat_id, order.get("last_id_msg_id")
            )
            if not msg_id:
                continue

            reply = order_id_reply(playerok_id)
            self._send_to_deal_chat(playerok_id, reply)
            self.db.record_id_reply(playerok_id, msg_id)

    def process_pending_orders(self):
        if not self.playerok:
            return
        for order in self.db.get_pending_orders():
            if self.stop_event.is_set():
                return
            if order.get("status") == "cancelled":
                continue
            if order.get("vexboost_order_id"):
                continue
            playerok_id = order["playerok_order_id"]
            link = self.check_chat_for_link(playerok_id)
            if not link:
                continue
            self._notify(
                f"🔗 Ссылка от покупателя #{playerok_id[:8]}\n"
                f"👤 {order.get('seller_name', '?')}\n"
                f"🔗 {link[:120]}"
            )
            self.create_vexboost_order(playerok_id, order["service_name"], link)

    def monitor_in_progress(self):
        for order in self.db.get_in_progress_orders():
            if self.stop_event.is_set():
                return
            if order.get("status") == "cancelled":
                continue
            self.check_order_status(order["playerok_order_id"])

    def process_restore_expired_items(self):
        if self.automation:
            self.automation.restore_expired_items()

    def process_bump_items(self):
        if self.automation:
            self.automation.tick_bump()

    def process_pending_relists(self):
        """Повтор перевыставления для отложенных заказов."""
        if not self.playerok:
            return
        for order in self.db.get_relist_pending_orders():
            if self.stop_event.is_set():
                return
            playerok_id = order["playerok_order_id"]
            item_id = order.get("item_id")
            if not item_id:
                item_id, _ = self._resolve_item_for_relist(playerok_id, order)
            if not item_id:
                continue
            status = self.playerok.get_deal_status(playerok_id) or ""
            if status not in (
                "CONFIRMED", "CONFIRMED_AUTOMATICALLY", "ROLLED_BACK",
            ) and status not in ("", "SENT"):
                continue
            if status == "SENT":
                if not self.playerok.wait_for_deal_finished(playerok_id, timeout=30):
                    continue
            ok = self.playerok.refill_item(
                item_id,
                self.relist_priority,
                order.get("price"),
                deal_id=playerok_id,
                use_browser_fallback=True,
            )
            if ok:
                self.db.set_relist_pending(playerok_id, False)
                self._note_relist_fee(playerok_id, self.relist_priority)
                self._notify(
                    f"🔄 Товар перевыставлен (отложено): {order.get('service_name', '?')}"
                )

    def run_once(self) -> bool:
        """Одна итерация: быстрая проверка заказов + фоновые задачи."""
        if self.stop_event.is_set():
            return False

        self.process_new_orders()
        self.process_pending_orders()
        if self._interruptible_sleep(self.orders_poll_interval):
            return False

        self._slow_tick += 1
        slow_every = max(1, self.status_check_interval // max(1, self.orders_poll_interval))
        if self._slow_tick < slow_every:
            return True

        self._slow_tick = 0
        self.monitor_in_progress()
        self.process_refill_requests()
        self.process_refill_reminders()
        self.process_review_events()
        self.process_order_id_requests()
        if self.auto_restore_sold:
            self.process_pending_relists()
        if self.automation:
            self.automation.tick_expired()
            self.process_bump_items()
        self.monitor_chats()
        return True

    def _interruptible_sleep(self, seconds: int) -> bool:
        """True = прервано (stop)."""
        for _ in range(seconds):
            if self.stop_event.is_set():
                return True
            time.sleep(1)
        return False

    def run(self):
        if not self.connect_playerok():
            return

        self._notify("🟢 <b>Автобот запущен</b>")

        try:
            while not self.stop_event.is_set():
                try:
                    if self._reconnect_event and self._reconnect_event.is_set():
                        self._reconnect_event.clear()
                    self.reload_config()
                    if not self.run_once():
                        break
                except Exception as e:
                    self._notify(f"⚠️ Ошибка итерации: {e}")
                    traceback.print_exc()
                    time.sleep(10)
        finally:
            if self.playerok:
                self.playerok.close()
            self._notify("🔴 <b>Автобот остановлен</b>")


class BotManager:
    """Управление потоком автобота."""

    def __init__(self, cm: ConfigManager = None, config_path: str = None, user_id: int = None):
        self.cm = cm or ConfigManager(config_path or "config.json")
        self.user_id = user_id
        self._orders_db = getattr(self.cm, "orders_db_path", None) or "orders.db"
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._reconnect_event = threading.Event()
        self._lock = threading.Lock()
        self.on_notify: Optional[Callable[[str], None]] = None
        self._last_error: Optional[str] = None
        self._started_at: Optional[datetime] = None

    @property
    def config(self) -> dict:
        return self.cm.config

    def reload_config(self):
        self.cm.reload()

    def request_reconnect(self):
        """Запросить немедленное переподключение к PlayerOK (смена VPN/прокси)."""
        self._reconnect_event.set()

    def _open_playerok_parser(self) -> Tuple[Optional[PlayerokParser], str]:
        auth = resolve_playerok_credentials(self.cm.config)
        if not auth:
            return None, "Не задан JWT/cookies PlayerOK"
        ua = self.cm.get_playerok_user_agent()
        last_err = ""
        for proxy in self.cm.get_playerok_connect_proxies():
            parser = None
            try:
                parser = PlayerokParser(cookies_dict=auth, proxy=proxy, user_agent=ua)
                if parser.login_to_playerok():
                    return parser, ""
                last_err = parser.last_error or "login failed"
                parser.close()
            except Exception as e:
                last_err = str(e)
                if parser:
                    parser.close()
        return None, last_err or "Не удалось подключиться к PlayerOK"

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> Tuple[bool, str]:
        if self.is_running():
            return False, "Бот уже запущен"

        token = self.cm.get("telegram", "bot_token")
        if not has_playerok_auth(self.cm.config):
            return False, "Не задан JWT PlayerOK"

        self._stop_event.clear()
        self._started_at = datetime.now()
        self._last_error = None

        def _target():
            try:
                bot = AutomationBot(self.cm, self._stop_event, self._reconnect_event)
                bot.on_notify = self.on_notify
                bot.run()
            except Exception as e:
                self._last_error = str(e)
                if self.on_notify:
                    self.on_notify(f"❌ Критическая ошибка: {e}")

        self._thread = threading.Thread(target=_target, daemon=True, name="AutomationBot")
        self._thread.start()
        return True, "Бот запускается..."

    def stop(self) -> Tuple[bool, str]:
        if not self.is_running():
            return False, "Бот не запущен"
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=15)
        return True, "Бот остановлен"

    def get_status_text(self) -> str:
        running = self.is_running()
        icon = "🟢" if running else "🔴"
        status = "Работает" if running else "Остановлен"
        settings = self.cm.get("settings", default={})

        lines = [
            f"{icon} <b>Статус:</b> {status}",
        ]
        if running and self._started_at:
            lines.append(f"⏱ Запущен: {self._started_at.strftime('%d.%m.%Y %H:%M')}")

        stats = OrderDatabase(self._orders_db).get_stats()
        lines += [
            "",
            f"📦 Заказов всего: {stats['total']}",
            f"⏳ Ожидают ссылку (накрутка): {stats['pending']}",
            f"🔄 В работе Vexboost: {stats['in_progress']}",
            f"✅ Завершено: {stats['completed']}",
            f"❌ Отменено: {stats.get('cancelled', 0)}",
            f"🛒 Обычных товаров: {stats.get('goods', 0)}",
            f"🚀 Заказов накрутки: {stats.get('boost', 0)}",
            "",
            f"💬 Просмотр чатов: {'вкл' if settings.get('enable_chat_viewing') else 'выкл'}",
            f"♻️ Восст. истёкших: {'вкл' if (settings.get('auto_restore_items') or {}).get('expired') else 'выкл'}",
            f"♻️ Восст. проданных: {'вкл' if (settings.get('auto_restore_items') or {}).get('sold', True) else 'выкл'}",
            f"⬆️ Поднятие товаров: {'вкл' if (settings.get('auto_bump_items') or {}).get('enabled') else 'выкл'}",
            f"✅ Автоподтв. сделок: {'вкл' if (settings.get('auto_complete_deals') or {}).get('enabled') else 'выкл'}",
            f"📦 Автовыдач: {len(settings.get('auto_deliveries') or [])}",
            f"✅ Автоподтв. товаров: {'вкл' if settings.get('auto_confirm_goods', True) else 'выкл'}",
            f"📋 Выставление: {settings.get('relist_priority', 'free')}",
            f"❓ Спрашивать перед выставлением: {'да' if settings.get('relist_ask_before') else 'нет'}",
            f"⏱ Проверка заказов: каждые {settings.get('orders_poll_interval', settings.get('check_interval', 5))}с",
        ]
        if self._last_error:
            lines.append(f"\n⚠️ Последняя ошибка: {self._last_error[:200]}")
        return "\n".join(lines)

    def fetch_chats_preview(self, limit: int = 10) -> List[str]:
        """Получить превью чатов (для Telegram, вне основного цикла)."""
        parser = None
        try:
            parser, err = self._open_playerok_parser()
            if not parser:
                return [f"❌ {err}"]
            chats = parser.get_chats(limit=limit)
            if not chats:
                return ["📭 Чатов нет"]
            return [parser.format_chat_preview(c) for c in chats]
        except Exception as e:
            return [f"❌ Ошибка: {e}"]
        finally:
            if parser:
                parser.close()

    def fetch_chat_messages(self, chat_id: str, limit: int = 15) -> List[str]:
        parser = None
        try:
            parser, err = self._open_playerok_parser()
            if not parser:
                return [f"❌ {err}"]
            messages = parser.get_chat_messages(chat_id, count=limit)
            if not messages:
                return ["📭 Сообщений нет"]
            result = []
            for msg in reversed(messages[-limit:]):
                user = (msg.get("user") or {}).get("username", "system")
                text = msg.get("text") or "—"
                created = (msg.get("createdAt") or "")[:16].replace("T", " ")
                result.append(f"<b>{user}</b> [{created}]\n{text}")
            return result
        except Exception as e:
            return [f"❌ Ошибка: {e}"]
        finally:
            if parser:
                parser.close()

    def get_vexboost_balance(self) -> Tuple[bool, str]:
        api_key = self.cm.get("vexboost", "api_key", default="") or ""
        if not api_key.strip():
            return False, "Ключ Vexboost не задан"
        try:
            vex = VexboostAPI(
                self.cm.get("vexboost", "api_key", default=""),
                self.cm.get("vexboost", "api_url", default=""),
            )
            data = vex.get_balance()
            if not data:
                return False, "Не удалось получить баланс"
            if data.get("error"):
                return False, str(data["error"])
            balance = data.get("balance", "?")
            currency = data.get("currency", "RUB")
            return True, f"💰 <b>Баланс Vexboost:</b> {balance} {currency}"
        except Exception as e:
            return False, f"Ошибка: {e}"

    def admin_cancel_order(self, playerok_id: str) -> Tuple[bool, str]:
        db = OrderDatabase(self._orders_db)
        order = db.get_order(playerok_id)
        if not order:
            return False, "Заказ не найден"

        vex_id = order.get("vexboost_order_id")
        if vex_id:
            try:
                vex = VexboostAPI(
                    self.cm.get("vexboost", "api_key", default=""),
                    self.cm.get("vexboost", "api_url", default=""),
                )
                vex.cancel_order(int(vex_id))
            except Exception:
                pass

        db.cancel_order(playerok_id)
        return True, f"Заказ #{playerok_id} отменён и убран из очереди"

    def admin_delete_order(self, playerok_id: str) -> Tuple[bool, str]:
        db = OrderDatabase(self._orders_db)
        if not db.get_order(playerok_id):
            return False, "Заказ не найден"
        db.delete_order(playerok_id)
        return True, f"Заказ #{playerok_id} удалён из базы"

    def admin_complete_order(self, playerok_id: str) -> Tuple[bool, str]:
        db = OrderDatabase(self._orders_db)
        if not db.get_order(playerok_id):
            return False, "Заказ не найден"
        db.mark_completed(playerok_id)
        order = db.get_order(playerok_id) or {}
        if order.get("order_type") == "boost":
            self._finalize_boost_sale_admin(playerok_id, db)
        return True, f"Заказ #{playerok_id} отмечен как завершённый"

    def _finalize_boost_sale_admin(self, playerok_id: str, db: OrderDatabase):
        order = db.get_order(playerok_id)
        if not order or order.get("order_type") != "boost":
            return
        if order.get("net_profit") is not None:
            return
        cfg = self.cm.config
        vex = VexboostAPI(
            cfg.get("vexboost", {}).get("api_key", ""),
            cfg.get("vexboost", {}).get("api_url", ""),
        )
        boost = self.cm.match_boost_product(order.get("service_name") or "")
        if order.get("boost_config_key"):
            boost = self.cm.get_boost_product_by_key(order["boost_config_key"]) or boost
        relist_priority = self.cm.get("settings", "relist_priority", default="free")
        calc = ProfitCalculator(cfg, vex, None, db)
        breakdown = calc.calculate(
            playerok_id, order, boost, relist_priority=relist_priority
        )
        db.record_profit(playerok_id, breakdown)
        if self.on_notify:
            self.on_notify(ProfitCalculator.format_notification(order, breakdown))

    def _note_relist_fee_admin(self, playerok_id: str, mode: str, db: OrderDatabase):
        order = db.get_order(playerok_id) or {}
        cfg = self.cm.config
        vex = VexboostAPI(
            cfg.get("vexboost", {}).get("api_key", ""),
            cfg.get("vexboost", {}).get("api_url", ""),
        )
        calc = ProfitCalculator(cfg, vex, None, db)
        fee = calc._premium_fee(order, mode)
        if fee <= 0 and mode not in ("free", "skip"):
            fee = calc.estimate_premium_by_price(order)
        db.record_relist_fee(playerok_id, fee, mode)

    def admin_refill_order(self, playerok_id: str) -> Tuple[bool, str]:
        db = OrderDatabase(self._orders_db)
        order = db.get_order(playerok_id)
        if not order or not order.get("vexboost_order_id"):
            return False, "Нет Vexboost ID для refill"
        vex = VexboostAPI(
            self.cm.get("vexboost", "api_key", default=""),
            self.cm.get("vexboost", "api_url", default=""),
        )
        result = vex.refill_order(int(order["vexboost_order_id"]))
        if result and not result.get("error"):
            db.record_refill(playerok_id, "admin")
            return True, f"♻️ Refill отправлен для Vexboost #{order['vexboost_order_id']}"
        err = (result or {}).get("error", "ошибка API")
        return False, str(err)

    def execute_relist(self, playerok_id: str, priority_mode: str) -> Tuple[bool, str]:
        """Перевыставить товар по заказу (ручное подтверждение из Telegram)."""
        db = OrderDatabase(self._orders_db)
        order = db.get_order(playerok_id)
        if not order:
            return False, "Заказ не найден"

        if priority_mode == "skip":
            db.set_relist_pending(playerok_id, False)
            return True, "Перевыставление пропущено"

        if priority_mode == "promo":
            priority_mode = "promotion"
        mode = priority_mode if priority_mode in ("free", "promotion", "auto") else "free"
        parser = None
        try:
            parser, err = self._open_playerok_parser()
            if not parser:
                return False, f"Не удалось подключиться к PlayerOK: {err}"
            item_id = order.get("item_id")
            item_price = order.get("price")
            if not item_id:
                deal = parser.get_deal(playerok_id)
                item = (deal.get("item") or {}) if deal else {}
                item_id = item.get("id")
                if not item_price or item_price == "N/A":
                    item_price = item.get("price")
            if not item_id:
                return False, "Не найден item_id — товар нельзя определить"

            order_status = order.get("status")
            if order_status in ("goods", "pending", "in_progress"):
                if parser.confirm_order(playerok_id):
                    db.mark_completed(playerok_id)
                time.sleep(2)

            if parser.refill_item(item_id, mode, item_price, deal_id=playerok_id):
                db.set_relist_pending(playerok_id, False)
                self._note_relist_fee_admin(playerok_id, mode, db)
                label = {"free": "бесплатно", "promotion": "с продвижением"}.get(mode, mode)
                return True, f"🔄 Товар перевыставлен ({label}): {order.get('service_name', '?')}"
            err = parser.last_error or "ошибка API"
            return False, f"Не удалось перевыставить: {err}"
        except Exception as e:
            return False, str(e)
        finally:
            if parser:
                parser.close()

    def admin_mute_order_chat(self, playerok_id: str) -> Tuple[bool, str]:
        parser = None
        try:
            parser, err = self._open_playerok_parser()
            if not parser:
                return False, err
            chat_id = parser.get_chat_id_for_deal(playerok_id)
            if not chat_id:
                return False, "Чат не найден"
            muted = self.cm.get("settings", "muted_chat_ids", default=[]) or []
            if chat_id not in muted:
                muted.append(chat_id)
                self.cm.set("settings", "muted_chat_ids", value=muted)
            return True, f"🔕 Уведомления чата отключены для заказа #{playerok_id}"
        except Exception as e:
            return False, str(e)
        finally:
            if parser:
                parser.close()

    def format_order_detail(self, order: dict) -> str:
        otype = "🚀 Накрутка" if order.get("order_type") == "boost" else "🛒 Товар"
        status_map = {
            "pending": "⏳ Ждёт ссылку",
            "in_progress": "🔄 В работе",
            "completed": "✅ Готов",
            "cancelled": "❌ Отменён",
            "goods": "🛒 Обычный",
        }
        st = status_map.get(order.get("status"), order.get("status"))
        lines = [
            f"📦 <b>Заказ #{order['playerok_order_id']}</b>",
            f"Тип: {otype}",
            f"Статус: {st}",
            f"👤 {order.get('seller_name', '?')}",
            f"📋 {order.get('service_name', '?')}",
            f"💰 {order.get('price', '?')}",
        ]
        if order.get("vexboost_order_id"):
            lines.append(f"🚀 Vexboost: #{order['vexboost_order_id']}")
        if order.get("link"):
            lines.append(f"🔗 {order['link'][:60]}")
        if order.get("refill_count"):
            lines.append(f"♻️ Refill запросов: {order['refill_count']}")
        if order.get("review_rating"):
            lines.append(f"⭐ Отзыв: {order['review_rating']}/5")
        if order.get("net_profit") is not None:
            lines.append(f"💵 Чистая прибыль: {float(order['net_profit']):.2f} ₽")
            if order.get("vexboost_cost") is not None:
                lines.append(f"🚀 Vexboost: −{float(order['vexboost_cost']):.2f} ₽")
        return "\n".join(lines)
