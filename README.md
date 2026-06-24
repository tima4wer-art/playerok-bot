# PLRK Bot — PlayerOK + Vexboost

Автоматизация продаж на **PlayerOK** с накруткой через **Vexboost**: приём заказов, запрос ссылки, выполнение накрутки, подтверждение сделок, refill, авто-восстановление и поднятие лотов.

---

## Быстрый старт (Windows — для теста)

1. Установите **Python 3.11+** с [python.org](https://www.python.org/downloads/) — отметьте **Add to PATH**.
2. Дважды кликните **`install.bat`** — создаст venv, зависимости, `.env` и `config.json`.
3. Заполните **`.env`**: `BOT_TOKEN`, `ADMIN_IDS`, `ENCRYPTION_KEY` и др.
4. Дважды кликните **`start.bat`** — мастер настройки (первый раз), затем запуск бота.
5. В Telegram: `/start` → cookies, Vexboost, прокси/VPN → **Запустить бота**.

Дополнительно: **`diagnose.bat`** — проверка подключения к PlayerOK.

---

## Установка на VDS (Debian 13 amd64)

> Полная инструкция: [DEPLOY_VDS.md](DEPLOY_VDS.md)

```bash
chmod +x install.sh start.sh
./install.sh
cp .env.example .env && nano .env
./start.sh
```

В Telegram: `/start` → cookies, Vexboost → **Запустить бота**.

---

## Подключение к PlayerOK

### HTTP-прокси (через бота)

Прокси задаются **только в настройках Telegram-бота**, не в `.env` и не из переменных окружения ОС.

1. **⚙️ → 🌐 Proxy / VPN → 🔀 Переключить на прокси**.
2. Добавьте прокси: `user:password@host:port`, `host:port:user:password` или `host:port`.
3. **🔍 Проверить все**.

### VPN (VDS с системным VPN/маршрутизацией)

1. Настройте VPN на сервере.
2. **⚙️ → 🌐 Proxy / VPN → 🛡 Переключить на VPN**.
3. В логах: `direct (VPN/без прокси)`.

### Cookies и User-Agent

1. Авторизуйтесь на [playerok.com](https://playerok.com).
2. Cookie-Editor → Export → **Header String** (с `token=eyJ...`).
3. User-Agent с [whatmyuseragent.com](https://whatmyuseragent.com) — **тот же браузер**.

> Cookies и прокси должны быть с **одного IP**.

### Telegram

- HTTP-прокси для Telegram — в боте (`settings.telegram_proxy`), не в `.env`.
- Либо VPN на сервере.

---

## Настройка через консоль

```bash
python setup_cli.py
python main.py setup
```

---

## Диагностика

```bash
python diagnose.py
```

---

## Команды

| Команда | Действие |
|---------|----------|
| `install.bat` / `./install.sh` | Установка зависимостей |
| `start.bat` / `./start.sh` | Запуск бота |
| `diagnose.bat` / `python diagnose.py` | Проверка подключения |
| `python setup_cli.py` | Интерактивная настройка |

---

## Лицензия

Проект для личного использования. Накрутка и автоматизация — на вашей ответственности.
