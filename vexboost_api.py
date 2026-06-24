import requests
from typing import Dict, Any, Optional


class VexboostAPI:
    def __init__(self, api_key: str, api_url: str):
        self.api_key = (api_key or "").strip()
        self.api_url = api_url
        self.session = requests.Session()
        self.quiet = True

    def _has_key(self) -> bool:
        return bool(self.api_key)

    def _log(self, msg: str):
        if not self.quiet:
            print(msg)

    def get_services(self) -> Optional[list]:
        """Получить список всех сервисов"""
        if not self._has_key():
            return None
        try:
            params = {"action": "services", "key": self.api_key}
            response = self.session.get(self.api_url, params=params, timeout=10)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            self._log(f"❌ Ошибка получения сервисов: {e}")
            return None

    def create_order(
        self, service_id: int, link: str, quantity: int
    ) -> Optional[Dict[str, Any]]:
        """Создать заказ на vexboost. При ошибке возвращает {"error": "..."}."""
        if not self._has_key():
            return {"error": "API ключ Vexboost не задан"}
        try:
            params = {
                "action": "add",
                "service": service_id,
                "link": link,
                "quantity": quantity,
                "key": self.api_key,
            }
            response = self.session.get(self.api_url, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            if "order" in data:
                self._log(f"✅ Заказ создан: #{data['order']}")
                return data

            err = data.get("error") or str(data)
            self._log(f"❌ Ошибка создания заказа: {err}")
            return {"error": err}
        except requests.RequestException as e:
            self._log(f"❌ Ошибка API: {e}")
            return {"error": str(e)}

    def get_order_status(self, order_id: int) -> Optional[Dict[str, Any]]:
        """Получить статус заказа"""
        if not self._has_key():
            return None
        try:
            params = {"action": "status", "order": order_id, "key": self.api_key}
            response = self.session.get(self.api_url, params=params, timeout=10)
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            return None

    def is_order_completed(self, order_id: int) -> bool:
        """Проверить завершен ли заказ"""
        status = self.get_order_status(order_id)
        if status and "status" in status:
            return status["status"] == "Completed"
        return False

    def _api_call(self, params: dict) -> Optional[Dict[str, Any]]:
        if not self._has_key():
            return None
        try:
            response = self.session.get(
                self.api_url, params={**params, "key": self.api_key}, timeout=10
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            return None

    def get_balance(self) -> Optional[Dict[str, Any]]:
        """Получить баланс аккаунта"""
        if not self._has_key():
            return None
        data = self._api_call({"action": "balance"})
        if data and "balance" in data:
            return data
        return data

    def refill_order(self, order_id: int) -> Optional[Dict[str, Any]]:
        """Запросить дозаказ (refill) на Vexboost"""
        data = self._api_call({"action": "refill", "order": order_id})
        if data and not self.quiet:
            print(f"♻️ Refill для заказа #{order_id}: {data}")
        return data

    def cancel_order(self, order_id: int) -> Optional[Dict[str, Any]]:
        """Отменить заказ на Vexboost"""
        data = self._api_call({"action": "cancel", "order": order_id})
        if data and not self.quiet:
            print(f"❌ Отмена Vexboost #{order_id}: {data}")
        return data
