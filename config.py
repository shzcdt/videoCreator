"""
Конфигурация приложения.
Загрузка переменных окружения и настройка параметров.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Загружаем .env файл
load_dotenv()

# ========== TELEGRAM ==========
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")

# ========== TIKTOK API ==========
TIKTOK_CLIENT_ID = os.getenv("TIKTOK_CLIENT_ID", "")
TIKTOK_CLIENT_SECRET = os.getenv("TIKTOK_CLIENT_SECRET", "")
TIKTOK_REDIRECT_URI = os.getenv("TIKTOK_REDIRECT_URI", "")
TIKTOK_SCOPES = os.getenv("TIKTOK_SCOPES", "video.upload video.publish video.analytics comment.list comment.publish").split()

# TikTok API endpoints (официальные v2)
TIKTOK_API_BASE_URL = "https://open.tiktokapis.com/v2"
TIKTOK_OAUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://oauth.tiktok.com/v2/oauth/token/"

# ========== DATABASE ==========
DATABASE_PATH = os.getenv("DATABASE_PATH", "./tiktok_bot.db")

# ========== LOGGING ==========
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_FILE = os.getenv("LOG_FILE", "./bot.log")

# ========== VIDEO LIMITS ==========
MAX_VIDEO_SIZE = int(os.getenv("MAX_VIDEO_SIZE", 524288000))  # 500MB
MAX_VIDEO_DURATION = int(os.getenv("MAX_VIDEO_DURATION", 600))  # 10 минут

# ========== API SETTINGS ==========
API_TIMEOUT = int(os.getenv("API_TIMEOUT", 30))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", 5))
RETRY_BASE_DELAY = float(os.getenv("RETRY_BASE_DELAY", 2.0))

# Проверка обязательных переменных
REQUIRED_ENV_VARS = [
    "TELEGRAM_BOT_TOKEN",
    "TIKTOK_CLIENT_ID",
    "TIKTOK_CLIENT_SECRET",
    "TIKTOK_REDIRECT_URI",
]

missing_vars = [var for var in REQUIRED_ENV_VARS if not os.getenv(var)]
if missing_vars:
    raise ValueError(f"Отсутствуют обязательные переменные окружения: {', '.join(missing_vars)}")

# Путь к корневой директории проекта
BASE_DIR = Path(__file__).parent.resolve()
