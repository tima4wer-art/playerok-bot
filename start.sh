#!/bin/bash
cd "$(dirname "$0")"

if [ ! -f .env ]; then
  echo "Файл .env не найден. Скопируйте .env.example и заполните:"
  echo "  cp .env.example .env && nano .env"
  exit 1
fi

if [ -f venv/bin/activate ]; then
  source venv/bin/activate
fi

if [ ! -f config.json ] && [ -f config.example.json ]; then
  cp config.example.json config.json
fi

python setup_cli.py --check-only 2>/dev/null || python setup_cli.py
exec python main.py
