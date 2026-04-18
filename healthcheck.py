"""
healthcheck.py — health check для Docker.
"""
import sys
import os

# Добавляем путь для импорта
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from infra.config import load_config

def main():
    try:
        config = load_config()

        # Проверяем что API ключи есть
        if not config.polymarket_api_key:
            print("ERROR: polymarket_api_key not configured")
            sys.exit(1)

        print("OK: bot configured")
        sys.exit(0)

    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()