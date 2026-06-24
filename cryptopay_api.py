#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Клиент Crypto Pay API (@CryptoBot)."""

import asyncio
from typing import Any, List, Optional

import requests

MAINNET_URL = "https://pay.crypt.bot/api"
TESTNET_URL = "https://testnet-pay.crypt.bot/api"

_ERROR_HINTS = {
    "UNAUTHORIZED": "неверный токен или неверный режим testnet/mainnet",
    "AMOUNT_INVALID": "некорректная сумма счёта",
    "CURRENCY_TYPE_INVALID": "валюта счёта не поддерживается",
}


class CryptoPayAPI:
    def __init__(self, token: str, testnet: bool = False):
        self.token = (token or "").strip()
        self.testnet = testnet
        self.base_url = TESTNET_URL if testnet else MAINNET_URL
        self.last_error = ""

    @classmethod
    def create(cls, token: str, testnet: bool = False) -> "CryptoPayAPI":
        api = cls(token, testnet)
        api.ensure_connected()
        return api

    def _format_error(self, data: dict) -> str:
        err = data.get("error") or {}
        if isinstance(err, dict):
            name = str(err.get("name") or err.get("code") or "ERROR")
            hint = _ERROR_HINTS.get(name)
            return f"{name}: {hint}" if hint else name
        return str(err) if err else "UNKNOWN"

    def _request(self, method: str, http_method: str, payload: Optional[dict] = None) -> Optional[Any]:
        if not self.token:
            self.last_error = "CRYPTOPAY_TOKEN не задан"
            return None
        url = f"{self.base_url}/{method}"
        headers = {"Crypto-Pay-API-Token": self.token}
        try:
            if http_method == "POST":
                resp = requests.post(url, headers=headers, json=payload or {}, timeout=30)
            else:
                resp = requests.get(url, headers=headers, params=payload or {}, timeout=30)
            data = resp.json()
            if data.get("ok"):
                self.last_error = ""
                return data.get("result")
            self.last_error = self._format_error(data)
        except Exception as exc:
            self.last_error = str(exc)
        return None

    def _post(self, method: str, payload: dict) -> Optional[dict]:
        result = self._request(method, "POST", payload)
        return result if isinstance(result, dict) else None

    def _get(self, method: str, params: dict) -> Optional[Any]:
        return self._request(method, "GET", params)

    def get_me(self) -> Optional[dict]:
        return self._get("getMe", {})

    def ensure_connected(self) -> bool:
        """Проверить токен; при ошибке попробовать другую сеть (testnet/mainnet)."""
        if not self.token:
            self.last_error = "CRYPTOPAY_TOKEN не задан"
            return False
        if self.get_me():
            return True

        alt_testnet = not self.testnet
        alt_url = TESTNET_URL if alt_testnet else MAINNET_URL
        saved_url = self.base_url
        self.base_url = alt_url
        if self.get_me():
            self.testnet = alt_testnet
            return True

        self.base_url = saved_url
        return False

    def create_invoice_rub(
        self,
        amount: int,
        description: str,
        payload: str,
        expires_in: int = 3600,
    ) -> Optional[dict]:
        if not self.ensure_connected():
            return None
        return self._post(
            "createInvoice",
            {
                "currency_type": "fiat",
                "fiat": "RUB",
                "amount": f"{float(amount):.2f}",
                "description": description[:1024],
                "payload": payload[:4096],
                "expires_in": expires_in,
            },
        )

    def get_invoices(self, invoice_ids: List[int]) -> List[dict]:
        if not invoice_ids:
            return []
        result = self._get("getInvoices", {"invoice_ids": ",".join(str(i) for i in invoice_ids)})
        if isinstance(result, dict):
            items = result.get("items") or []
            return items if isinstance(items, list) else []
        if isinstance(result, list):
            return result
        return []

    def get_invoice(self, invoice_id: int) -> Optional[dict]:
        items = self.get_invoices([invoice_id])
        return items[0] if items else None

    async def create_invoice_rub_async(self, *args, **kwargs) -> Optional[dict]:
        return await asyncio.to_thread(self.create_invoice_rub, *args, **kwargs)

    async def get_invoice_async(self, invoice_id: int) -> Optional[dict]:
        return await asyncio.to_thread(self.get_invoice, invoice_id)

    async def ensure_connected_async(self) -> bool:
        return await asyncio.to_thread(self.ensure_connected)
