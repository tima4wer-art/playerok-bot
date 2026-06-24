#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import time
from typing import Any, Dict, List, Optional, Tuple

from order_database import OrderDatabase
from playerok_parser import PlayerokParser
from vexboost_api import VexboostAPI


def _parse_amount(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


class ProfitCalculator:
    """Расчёт чистой прибыли с продажи накрутки."""

    _services_cache: Dict[str, Tuple[float, Dict[int, float]]] = {}
    _SERVICES_TTL = 300.0

    _TELEGRAM_KW = ("telegram", "телеграм", "телеграмм")
    _TIKTOK_KW = ("tiktok", "tik tok", "тикток", "тик ток")

    def __init__(
        self,
        config: dict,
        vex: Optional[VexboostAPI],
        playerok: Optional[PlayerokParser] = None,
        db: Optional[OrderDatabase] = None,
    ):
        self.config = config or {}
        self.vex = vex
        self.playerok = playerok
        self.db = db

    def _profit_cfg(self) -> dict:
        return self.config.get("profit") or {}

    def _cache_key(self) -> str:
        vex = self.config.get("vexboost") or {}
        return f"{vex.get('api_url', '')}|{vex.get('api_key', '')[:8]}"

    def detect_sale_category(self, order: dict) -> str:
        name = (order.get("service_name") or "").lower()
        if any(k in name for k in self._TELEGRAM_KW):
            return "telegram"
        if any(k in name for k in self._TIKTOK_KW):
            return "tiktok"
        return "default"

    def sale_fee_percent(self, order: dict) -> float:
        cfg = self._profit_cfg()
        by_cat = cfg.get("sale_fee_by_category") or {}
        category = self.detect_sale_category(order)
        if category in by_cat:
            return _parse_amount(by_cat[category]) or 20.0
        return _parse_amount(cfg.get("sale_fee_percent")) or 20.0

    def _service_rates(self) -> Dict[int, float]:
        key = self._cache_key()
        cached = self._services_cache.get(key)
        if cached and time.time() - cached[0] < self._SERVICES_TTL:
            return cached[1]
        rates: Dict[int, float] = {}
        if self.vex:
            services = self.vex.get_services()
            if isinstance(services, list):
                for svc in services:
                    sid = svc.get("service")
                    if sid is None:
                        continue
                    rates[int(sid)] = _parse_amount(svc.get("rate"))
        self._services_cache[key] = (time.time(), rates)
        return rates

    def _vex_charge(self, order_id: int) -> Optional[float]:
        if not self.vex or not order_id:
            return None
        status = self.vex.get_order_status(int(order_id))
        if not status or "charge" not in status:
            return None
        charge = _parse_amount(status.get("charge"))
        currency = (status.get("currency") or "RUB").upper()
        if currency in ("USD", "USDT"):
            rate = _parse_amount(self._profit_cfg().get("usd_to_rub")) or 100.0
            charge *= rate
        return round(charge, 2)

    def _vex_cost_from_rate(self, service_id: int, quantity: int) -> float:
        rate = self._service_rates().get(int(service_id), 0.0)
        if rate <= 0 or quantity <= 0:
            return 0.0
        return round(rate * quantity / 1000.0, 2)

    def _vexboost_cost(self, order: dict, boost: Optional[dict]) -> Tuple[float, str]:
        total = 0.0
        parts: List[str] = []

        if order.get("is_combo"):
            services = self.db.get_combo_services(order) if self.db else []
            for svc in services:
                vex_id = svc.get("vexboost_order_id")
                qty = int(svc.get("quantity") or 0)
                sid = svc.get("service_id")
                charge = self._vex_charge(vex_id) if vex_id else None
                if charge is None and sid and qty:
                    charge = self._vex_cost_from_rate(int(sid), qty)
                if charge:
                    total += charge
                    label = svc.get("label") or f"ID {sid}"
                    parts.append(f"{label}: {charge:.2f} ₽")
            return round(total, 2), "; ".join(parts) if parts else "комбо"

        vex_id = order.get("vexboost_order_id")
        qty = int(order.get("vexboost_quantity") or 0)
        sid = (boost or {}).get("service_id")
        charge = self._vex_charge(vex_id) if vex_id else None
        if charge is None and sid and qty:
            charge = self._vex_cost_from_rate(int(sid), qty)
        if charge is None:
            charge = 0.0
        detail = f"Vexboost #{vex_id}: {charge:.2f} ₽" if vex_id else f"расчёт по тарифу: {charge:.2f} ₽"
        return round(charge, 2), detail

    def _sale_info(self, playerok_id: str, order: dict) -> Tuple[float, float, float, float, str]:
        """sale_price, sale_commission, seller_income, fee_percent, category."""
        sale_price = OrderDatabase._parse_price(order.get("price"))
        cfg = self._profit_cfg()
        category = self.detect_sale_category(order)
        fee_pct = self.sale_fee_percent(order)

        if cfg.get("use_playerok_api_fees") and self.playerok:
            deal = self.playerok.get_deal(playerok_id)
            item = (deal or {}).get("item") or {}
            item_id = item.get("id") or order.get("item_id")
            if item_id and (not item.get("rawPrice") and not item.get("feeMultiplier")):
                full = self.playerok.get_item_info(item_id, playerok_id)
                if full:
                    item = {**item, **full}

            price = _parse_amount(item.get("price"))
            raw_price = _parse_amount(item.get("rawPrice"))
            fee_mult = _parse_amount(item.get("feeMultiplier"))

            if price > 0:
                sale_price = price
            if raw_price > 0 and sale_price > raw_price:
                commission = round(sale_price - raw_price, 2)
                pct = round(commission / sale_price * 100, 1) if sale_price else fee_pct
                return sale_price, commission, round(raw_price, 2), pct, category
            if fee_mult > 0 and sale_price > 0:
                commission = round(sale_price * fee_mult, 2)
                pct = round(fee_mult * 100, 1)
                return sale_price, commission, round(sale_price - commission, 2), pct, category

        commission = round(sale_price * fee_pct / 100.0, 2)
        return sale_price, commission, round(sale_price - commission, 2), fee_pct, category

    def estimate_premium_by_price(self, order: dict) -> float:
        cfg = self._profit_cfg()
        default = _parse_amount(cfg.get("premium_fee_default")) or 25.0
        ref_price = _parse_amount(cfg.get("premium_reference_price")) or 120.0
        sale_price = OrderDatabase._parse_price(order.get("price"))

        tiers = cfg.get("premium_fee_by_price") or []
        if tiers and sale_price > 0:
            for tier in tiers:
                tier_price = _parse_amount(tier.get("item_price"))
                if tier_price > 0 and abs(sale_price - tier_price) <= 2:
                    return round(_parse_amount(tier.get("premium_fee")), 2)

        if sale_price <= 0:
            return default
        if sale_price >= ref_price:
            return default
        return round(default * sale_price / ref_price, 2)

    def _premium_fee(self, order: dict, relist_mode: str) -> float:
        stored = order.get("premium_fee")
        if stored is not None and _parse_amount(stored) > 0:
            return round(_parse_amount(stored), 2)

        cfg = self._profit_cfg()
        mode = (order.get("relist_mode") or relist_mode or "free").lower()

        if cfg.get("premium_always"):
            return self.estimate_premium_by_price(order)

        if mode in ("free", "skip"):
            return 0.0

        if mode in ("promotion", "promo", "auto"):
            item_id = order.get("item_id")
            item_price = order.get("price")
            if item_id and self.playerok:
                api_fee = self.playerok.estimate_relist_premium_fee(
                    item_id, item_price, mode
                )
                if api_fee > 0:
                    return round(api_fee, 2)
            return self.estimate_premium_by_price(order)

        return 0.0

    def _withdrawal_fee(self, amount: float) -> float:
        if amount <= 0:
            return 0.0
        cfg = self._profit_cfg()
        min_amount = _parse_amount(cfg.get("withdrawal_min_amount")) or 500.0
        if amount < min_amount:
            return 0.0
        pct = _parse_amount(cfg.get("withdrawal_fee_percent")) or 6.0
        return round(amount * pct / 100.0, 2)

    def calculate(
        self,
        playerok_id: str,
        order: dict,
        boost: Optional[dict],
        *,
        relist_priority: str = "free",
    ) -> Dict[str, Any]:
        sale_price, sale_commission, seller_income, fee_pct, category = self._sale_info(
            playerok_id, order
        )
        vexboost_cost, vex_detail = self._vexboost_cost(order, boost)
        premium_fee = self._premium_fee(order, relist_priority)
        withdrawal_fee = self._withdrawal_fee(seller_income)
        cfg = self._profit_cfg()
        net_profit = round(
            seller_income - premium_fee - withdrawal_fee - vexboost_cost, 2
        )

        category_labels = {
            "telegram": "Telegram",
            "tiktok": "TikTok",
            "default": "PlayerOK",
        }

        return {
            "sale_price": sale_price,
            "sale_commission": sale_commission,
            "seller_income": seller_income,
            "sale_fee_percent": fee_pct,
            "sale_category": category,
            "sale_category_label": category_labels.get(category, category),
            "premium_fee": premium_fee,
            "withdrawal_fee": withdrawal_fee,
            "withdrawal_fee_percent": _parse_amount(cfg.get("withdrawal_fee_percent")) or 6.0,
            "withdrawal_min_amount": _parse_amount(cfg.get("withdrawal_min_amount")) or 500.0,
            "vexboost_cost": vexboost_cost,
            "net_profit": net_profit,
            "relist_mode": order.get("relist_mode") or relist_priority,
            "vexboost_detail": vex_detail,
        }

    @staticmethod
    def format_notification(order: dict, breakdown: dict) -> str:
        oid = (order.get("playerok_order_id") or "")[:8]
        service = order.get("service_name") or "?"
        cat = breakdown.get("sale_category_label") or "PlayerOK"
        fee_pct = breakdown.get("sale_fee_percent", 20)
        lines = [
            f"💵 <b>Прибыль с продажи</b> #{oid}",
            f"📦 {service}",
            f"💰 Цена продажи: {breakdown['sale_price']:.2f} ₽",
            f"🏦 Комиссия {cat} ({fee_pct:g}%): −{breakdown['sale_commission']:.2f} ₽",
        ]
        if breakdown.get("premium_fee", 0) > 0:
            lines.append(f"📈 Premium выставление: −{breakdown['premium_fee']:.2f} ₽")
        if breakdown.get("withdrawal_fee", 0) > 0:
            wmin = int(breakdown.get("withdrawal_min_amount", 500))
            wpct = breakdown.get("withdrawal_fee_percent", 6)
            lines.append(
                f"💳 Комиссия вывода (от {wmin} ₽, {wpct:g}%): −{breakdown['withdrawal_fee']:.2f} ₽"
            )
        else:
            wmin = int(breakdown.get("withdrawal_min_amount", 500))
            lines.append(f"💳 Комиссия вывода: 0 ₽ (до {wmin} ₽ на балансе)")
        lines += [
            f"🚀 Себестоимость Vexboost: −{breakdown['vexboost_cost']:.2f} ₽",
            f"✅ <b>Чистая прибыль: {breakdown['net_profit']:.2f} ₽</b>",
        ]
        return "\n".join(lines)

    @staticmethod
    def format_short(breakdown: dict) -> str:
        return (
            f"💵 Чистая прибыль: {breakdown.get('net_profit', 0):.2f} ₽ "
            f"(продажа {breakdown.get('sale_price', 0):.2f}, "
            f"Vexboost −{breakdown.get('vexboost_cost', 0):.2f})"
        )
