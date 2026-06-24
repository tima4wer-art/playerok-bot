#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Автоматизация PlayerOK — порт логики из playerok-universal:
  ♻️ восстановление (проданные / истёкшие)
  ⬆️ поднятие товаров (bump)
  ✅ автоподтверждение сделок
  📦 авто-выдача
"""

import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from config_manager import ConfigManager
from playerok_parser import PlayerokParser


class PlayerokAutomation:
    """Обёртка над PlayerokParser с фильтрами included/excluded/all."""

    def __init__(
        self,
        cm: ConfigManager,
        parser: PlayerokParser,
        notify: Callable[..., None],
        *,
        relist_priority: str = "free",
        relist_ask_before: bool = False,
        on_relisted: Optional[Callable[[str, str], None]] = None,
    ):
        self.cm = cm
        self.parser = parser
        self.notify = notify
        self.relist_priority = relist_priority
        self.relist_ask_before = relist_ask_before
        self.on_relisted = on_relisted
        self._last_bump = 0.0
        self._last_expired = 0.0

    def reload_settings(
        self,
        *,
        relist_priority: str = "free",
        relist_ask_before: bool = False,
    ):
        self.relist_priority = relist_priority
        self.relist_ask_before = relist_ask_before

    # ── filters ─────────────────────────────────────────────

    def _match(self, item_name: str, section: str) -> bool:
        if section == "restore":
            return self.cm.should_restore_item(item_name)
        if section == "bump":
            return self.cm.should_bump_item(item_name)
        if section == "complete":
            return self.cm.should_complete_deal(item_name)
        return True

    # ── restore (sold / expired) ──────────────────────────

    def restore_sold_enabled(self, *, for_goods: bool = False, for_boost: bool = False) -> bool:
        cfg = self.cm.get_auto_restore_items()
        return bool(cfg.get("sold", True))

    def restore_item(
        self,
        item_id: str,
        item_name: str,
        item_price: Any = None,
        *,
        deal_id: str = None,
        skip_deal_wait: bool = False,
    ) -> bool:
        if not self._match(item_name, "restore"):
            return False
        ok = self.parser.refill_item(
            item_id,
            self.relist_priority,
            item_price,
            deal_id=deal_id,
            skip_deal_wait=skip_deal_wait,
        )
        if ok:
            self.notify(f"♻️ Товар восстановлен: {item_name}")
            if self.on_relisted and deal_id:
                self.on_relisted(deal_id, self.relist_priority)
        return ok

    def restore_on_paid(
        self,
        playerok_id: str,
        order: Dict[str, Any],
        *,
        for_goods: bool = False,
        for_boost: bool = False,
        on_pending: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Сразу после оплаты — копия лота (ItemPaidEvent)."""
        if not self.restore_sold_enabled(for_goods=for_goods, for_boost=for_boost):
            return False

        service_name = order.get("service") or ""
        if not self._match(service_name, "restore"):
            return False

        item_id = order.get("item_id")
        item_price = order.get("price")

        if not item_id:
            sold = self.parser.find_sold_item_by_name(service_name)
            if sold:
                item_id = sold.get("id")
                item_price = sold.get("price") or item_price
        else:
            time.sleep(1)

        if not item_id:
            if on_pending:
                on_pending()
            self.notify(
                f"⏳ Ждём SOLD для восстановления: {service_name}",
                console=False,
            )
            return False

        if self.relist_ask_before:
            if on_pending:
                on_pending()
            return False

        ok = self.restore_item(
            item_id,
            service_name,
            item_price,
            deal_id=playerok_id,
            skip_deal_wait=True,
        )
        if not ok and on_pending:
            on_pending()
        return ok

    def restore_expired_items(self) -> int:
        cfg = self.cm.get_auto_restore_items()
        if not cfg.get("expired"):
            return 0

        restored = 0
        seen: set = set()
        try:
            for item in self.parser.get_my_items(statuses=["EXPIRED"], count=50):
                item_id = item.get("id")
                if not item_id or item_id in seen:
                    continue
                name = item.get("name") or "?"
                if not self._match(name, "restore"):
                    continue
                seen.add(item_id)
                time.sleep(0.5)
                if self.restore_item(
                    item_id, name, item.get("price"), skip_deal_wait=True
                ):
                    restored += 1
        except Exception as e:
            self.notify(f"⚠️ Ошибка восстановления истёкших: {e}")
        return restored

    def tick_expired(self, interval: float = 45.0) -> int:
        now = time.time()
        if now - self._last_expired < interval:
            return 0
        self._last_expired = now
        return self.restore_expired_items()

    # ── bump ──────────────────────────────────────────────

    def bump_item(self, item: Dict[str, Any]) -> bool:
        name = item.get("name") or "?"
        if not self._match(name, "bump"):
            return False
        item_id = item.get("id")
        if not item_id:
            return False
        ok = self.parser.bump_item(item_id, item.get("price") or item.get("rawPrice"))
        if ok:
            seq = item.get("sequence", "?")
            self.notify(f"⬆️ Товар поднят: {name} (позиция → 1, было {seq})")
        else:
            err = self.parser.last_error or "ошибка"
            self.notify(f"⚠️ Не удалось поднять «{name}»: {err}")
        return ok

    def bump_all_items(self) -> int:
        cfg = self.cm.get_auto_bump_items()
        if not cfg.get("enabled"):
            return 0

        bumped = 0
        try:
            items = self.parser.get_my_items(statuses=["APPROVED"], count=100)
            for item in items:
                priority = (item.get("priority") or "").upper()
                if priority in ("", "DEFAULT", "FREE"):
                    continue
                if self.bump_item(item):
                    bumped += 1
                    time.sleep(1)
        except Exception as e:
            self.notify(f"⚠️ Ошибка поднятия товаров: {e}")

        cfg["last_time"] = datetime.now().isoformat()
        self.cm.set("settings", "auto_bump_items", value=cfg)
        return bumped

    def tick_bump(self) -> int:
        cfg = self.cm.get_auto_bump_items()
        if not cfg.get("enabled"):
            return 0
        interval = int(cfg.get("interval") or 3600)
        last = cfg.get("last_time") or ""
        if last:
            try:
                last_dt = datetime.fromisoformat(last)
                if (datetime.now() - last_dt).total_seconds() < interval:
                    return 0
            except ValueError:
                pass
        return self.bump_all_items()

    # ── auto complete deals ─────────────────────────────

    def auto_complete_deal(self, playerok_id: str, service_name: str) -> bool:
        if not self.cm.get_auto_complete_deals().get("enabled"):
            return False
        if not self._match(service_name, "complete"):
            return False
        if self.parser.confirm_order(playerok_id):
            self.notify(f"✅ Сделка автоподтверждена: {service_name}")
            return True
        err = self.parser.last_error or "ошибка API"
        self.notify(f"⚠️ Автоподтверждение #{playerok_id[:8]}: {err}")
        return False

    # ── auto deliveries ─────────────────────────────────

    def process_auto_delivery(
        self,
        playerok_id: str,
        service_name: str,
        chat_id: Optional[str],
    ) -> bool:
        """Авто-выдача по ключевым фразам (piece / message)."""
        if not chat_id:
            chat_id = self.parser.get_chat_id_for_deal(playerok_id)
        if not chat_id:
            return False

        deliveries = self.cm.get_auto_deliveries()
        name_lower = (service_name or "").lower()
        changed = False

        for i, entry in enumerate(list(deliveries)):
            phrases = entry.get("keyphrases") or []
            if not any(
                p.lower() in name_lower or name_lower == p.lower()
                for p in phrases
                if p
            ):
                continue

            if entry.get("piece"):
                goods = list(entry.get("goods") or [])
                if not goods:
                    break
                good = goods[0]
                if self.parser.send_chat_message(chat_id, str(good)):
                    self.notify(
                        f"📦 Автовыдача «{good[:40]}» → {service_name} "
                        f"(осталось {len(goods) - 1})"
                    )
                    deliveries[i]["goods"] = goods[1:]
                    changed = True
            else:
                lines = entry.get("message") or []
                text = "\n".join(str(x) for x in lines if x)
                if text and self.parser.send_chat_message(chat_id, text):
                    self.notify(f"📦 Автовыдача (сообщение) → {service_name}")
            break

        if changed:
            self.cm.set_auto_deliveries(deliveries)
        return changed
