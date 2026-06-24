# Развёртывание PLRK Bot на VDS (Debian 13 amd64)

Пошаговая инструкция для переноса бота на сервер **Debian 13 (Trixie) amd64** или Ubuntu 22.04+.

---

## 1. Что нужно на сервере

| Требование | Минимум |
|------------|---------|
| ОС | **Debian 13 amd64** / Ubuntu 22.04+ |
| RAM | 512 MB (рекомендуется 1 GB) |
| Python | 3.11 или 3.12 |
| Сеть | Доступ к `api.telegram.org`, `playerok.com`, `vexboost.ru` |

**Прокси на сервере:**

- Прокси **не задаются** в `.env` и не подхватываются из переменных окружения ОС.
- HTTP-прокси для PlayerOK и Telegram добавляются **только через Telegram-бота**: ⚙️ → 🌐 Proxy / VPN.
- Если на VDS настроен системный VPN/маршрутизация — выберите в боте режим **VPN** (прямое соединение через туннель).

---

## 2. Файлы для копирования на сервер

Скопируйте **только** эти файлы (без `venv`, `data`, локальных секретов):

```
plrk-bot/
├── main.py
├── telegram_panel.py
├── bot_engine.py
├── bot_registry.py
├── config_manager.py
├── user_config.py
├── user_database.py
├── order_database.py
├── auth_utils.py
├── playerok_parser.py
├── playerok_automation.py
├── playerok_browser.py
├── playerok_cacert.pem
├── proxy_utils.py
├── profit_calculator.py
├── vexboost_api.py
├── cryptopay_api.py
├── subscription.py
├── security.py
├── env_config.py
├── web_panel.py
├── diagnose.py
├── setup_cli.py
├── requirements.txt
├── config.example.json
├── .env.example
├── install.sh
├── start.sh
├── plrk-bot.service.example
├── Dockerfile              # опционально
└── docker-compose.yml      # опционально
```

**Не копировать:**

- `venv/`, `.venv/` — создаётся на сервере через `install.sh`
- `data/` — создаётся при первом запуске
- `.env`, `config.json` — создайте на сервере из примеров

---

## 3. Установка на Debian 13 amd64

```bash
# 1. Загрузите проект
scp -r plrk-bot/ user@your-vds:/opt/plrk-bot

# 2. Подключитесь
ssh user@your-vds
cd /opt/plrk-bot

# 3. Системные пакеты (Debian 13)
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git ca-certificates

# 4. Установка Python-зависимостей
chmod +x install.sh start.sh
./install.sh

# 5. Секреты
cp .env.example .env
nano .env
```

### Заполните `.env`

```env
BOT_TOKEN=                         # @BotFather
ADMIN_IDS=                         # Ваш Telegram ID
ENCRYPTION_KEY=                    # python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
CRYPTOPAY_TOKEN=                   # @CryptoBot → Crypto Pay
CRYPTOPAY_TESTNET=false
NEWS_CHANNEL=                        # @channel
DATA_DIR=data
WEB_HOST=127.0.0.1
WEB_PORT=8080
WEB_PANEL_TOKEN=
```

Прокси в `.env` **не нужны** — только через бота.

```bash
# 6. Запуск
./start.sh
```

В Telegram: `/start` → cookies, Vexboost → при необходимости ⚙️ → Proxy / VPN → **Запустить бота**.

---

## 4. systemd-сервис (24/7)

```bash
sudo cp plrk-bot.service.example /etc/systemd/system/plrk-bot.service
sudo nano /etc/systemd/system/plrk-bot.service   # User, WorkingDirectory

sudo useradd -r -m -d /opt/plrk-bot plrk 2>/dev/null || true
sudo chown -R plrk:plrk /opt/plrk-bot

sudo systemctl daemon-reload
sudo systemctl enable plrk-bot
sudo systemctl start plrk-bot
sudo systemctl status plrk-bot

journalctl -u plrk-bot -f
```

---

## 5. Docker (альтернатива)

```bash
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
```

---

## 6. Режим VPN на VDS

1. Настройте VPN/маршрутизацию на сервере (WireGuard, OpenVPN, системный прокси на уровне ОС).
2. Проверьте:
   ```bash
   curl -s ifconfig.me
   curl -I https://playerok.com
   ```
3. В боте: **⚙️ → 🌐 Proxy / VPN → 🛡 Переключить на VPN**.
4. В логах: `direct (VPN/без прокси)` — HTTP-прокси из настроек бота не используются.

---

## 7. Режим прокси (через бота)

1. **⚙️ → Proxy / VPN → 🔀 Переключить на прокси**.
2. Добавьте HTTP-прокси: `user:pass@host:port`.
3. **🔍 Проверить все**.

Cookies PlayerOK и прокси должны быть с **одного IP**.

---

## 8. Диагностика

```bash
source venv/bin/activate
python diagnose.py
```

---

## 9. Бэкап

```bash
tar czf plrk-backup-$(date +%F).tar.gz data/ .env
```

---

## 10. Обновление

```bash
sudo systemctl stop plrk-bot
# Замените .py файлы (data/ и .env не трогать)
source venv/bin/activate && pip install -r requirements.txt
sudo systemctl start plrk-bot
```

---

## 11. Частые проблемы

| Проблема | Решение |
|----------|---------|
| VPN включён, но в логах `proxy=...` | Режим VPN в боте + перезапуск |
| PlayerOK — bot check | Обновите cookies; проверьте IP |
| Telegram не отвечает | Добавьте `telegram_proxy` в боте или VPN на сервере |
| `ENCRYPTION_KEY` не задан | Сгенерируйте и добавьте в `.env` |

---

## 12. Безопасность

- Long polling — входящие порты не нужны.
- Веб-панель (`WEB_PORT`) — только localhost или за reverse proxy + HTTPS.
- Не коммитьте `.env`, `config.json`, `data/`.
