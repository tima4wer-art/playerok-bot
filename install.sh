#!/bin/bash
set -e
cd "$(dirname "$0")"

echo ""
echo "========================================"
echo "  PLRK Bot — установка (Debian/Ubuntu)"
echo "========================================"
echo ""

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" &>/dev/null; then
  echo "Python 3 не найден."
  echo "Debian 13: sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi

PY_VER=$("$PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
echo "Python $PY_VER"

if [ ! -d venv ]; then
  echo "Создаю venv..."
  "$PYTHON" -m venv venv
fi

source venv/bin/activate
pip install --upgrade pip -q
pip install -r requirements.txt

if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  echo "Создан .env из примера — заполните секреты перед запуском"
fi

if [ ! -f config.json ] && [ -f config.example.json ]; then
  cp config.example.json config.json
  echo "Создан config.json из примера"
fi

mkdir -p data data/users

echo ""
echo "[OK] Установка завершена."
echo ""
echo "  1. Заполните .env (BOT_TOKEN, ADMIN_IDS, ENCRYPTION_KEY, ...)"
echo "  2. Настройка:  ./venv/bin/python setup_cli.py"
echo "  3. Запуск:     ./start.sh"
echo ""
