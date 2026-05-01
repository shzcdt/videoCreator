"""
Точка входа для запуска Telegram бота.
"""

import asyncio
import logging
import signal
import sys

from utils import setup_logger
import config

# Настройка логгера
logger = setup_logger(__name__)


def signal_handler(sig, frame):
    """Обработчик сигналов для graceful shutdown."""
    logger.info(f"Получен сигнал {sig}, завершение работы...")
    sys.exit(0)


async def main():
    """Основная функция запуска."""
    # Регистрация обработчиков сигналов
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    logger.info("=" * 50)
    logger.info("TikTok Telegram Bot")
    logger.info("=" * 50)
    logger.info(f"Python version: {sys.version}")
    logger.info(f"Log level: {config.LOG_LEVEL}")
    logger.info(f"Database: {config.DATABASE_PATH}")
    logger.info("=" * 50)
    
    # Импорт бота (чтобы избежать циклических импортов)
    from bot import main as bot_main
    
    try:
        await bot_main()
    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем")
    except Exception as e:
        logger.exception(f"Критическая ошибка: {e}")
        raise
    finally:
        logger.info("Приложение завершено")


if __name__ == "__main__":
    # Запуск асинхронного цикла событий
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        logger.exception(f"Ошибка при запуске: {e}")
        sys.exit(1)
