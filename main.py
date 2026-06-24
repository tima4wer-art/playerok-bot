#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Точка входа PLRK Bot."""

import sys

from telegram_panel import run_telegram_panel


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("setup", "configure"):
        from setup_cli import configure
        configure()
        return
    run_telegram_panel()


if __name__ == "__main__":
    main()
