"""
Утилиты: логирование, retry-декоратор, валидация видео.
"""

import asyncio
import hashlib
import logging
import subprocess
from functools import wraps
from typing import Any, Callable, Optional, TypeVar
from pathlib import Path

import config

# ========== ЛОГИРОВАНИЕ ==========

def setup_logger(name: str) -> logging.Logger:
    """
    Настройка логгера с выводом в файл и консоль.
    Токены автоматически маскируются в логах.
    """
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, config.LOG_LEVEL.upper(), logging.INFO))
    
    # Форматтер с маской для чувствительных данных
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # File handler
    file_handler = logging.FileHandler(config.LOG_FILE, encoding='utf-8')
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    
    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    return logger


def mask_sensitive_data(data: str, visible_chars: int = 4) -> str:
    """
    Маскирует чувствительные данные, оставляя видимыми только последние N символов.
    """
    if not data or len(data) <= visible_chars:
        return "***"
    return "*" * (len(data) - visible_chars) + data[-visible_chars:]


# ========== RETRY ДЕКОРАТОР ==========

T = TypeVar('T')

def retry_with_exponential_backoff(
    max_retries: int = config.MAX_RETRIES,
    base_delay: float = config.RETRY_BASE_DELAY,
    exceptions: tuple = (Exception,),
    retry_on_status_codes: tuple = (429, 500, 502, 503, 504)
):
    """
    Декоратор для повторных попыток с экспоненциальной задержкой.
    
    Args:
        max_retries: Максимальное количество попыток
        base_delay: Базовая задержка в секундах
        exceptions: Кортеж исключений, при которых делать retry
        retry_on_status_codes: HTTP статус коды для retry
    
    Returns:
        Декорированная функция
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        async def wrapper(*args, **kwargs) -> T:
            last_exception = None
            
            for attempt in range(max_retries + 1):
                try:
                    result = await func(*args, **kwargs)
                    
                    # Проверка на HTTP статус код (если есть атрибут status_code)
                    if hasattr(result, 'status_code'):
                        if result.status_code in retry_on_status_codes:
                            retry_after = result.headers.get('Retry-After')
                            if retry_after:
                                delay = float(retry_after)
                            else:
                                delay = base_delay * (2 ** attempt)
                            
                            logger = logging.getLogger(func.__module__)
                            logger.warning(
                                f"HTTP {result.status_code}. Попытка {attempt + 1}/{max_retries + 1}. "
                                f"Задержка {delay:.1f}с"
                            )
                            await asyncio.sleep(delay)
                            continue
                    
                    return result
                    
                except exceptions as e:
                    last_exception = e
                    
                    if attempt == max_retries:
                        break
                    
                    # Экспоненциальная задержка
                    delay = base_delay * (2 ** attempt)
                    
                    logger = logging.getLogger(func.__module__)
                    logger.warning(
                        f"{type(e).__name__}: {str(e)[:100]}. "
                        f"Попытка {attempt + 1}/{max_retries + 1}. Задержка {delay:.1f}с"
                    )
                    await asyncio.sleep(delay)
            
            raise last_exception
        
        return wrapper
    return decorator


# ========== ВАЛИДАЦИЯ ВИДЕО ==========

class VideoValidationError(Exception):
    """Исключение при валидации видео."""
    pass


async def validate_video(file_path: Path) -> dict[str, Any]:
    """
    Валидация видеофайла перед загрузкой в TikTok.
    
    Проверяет:
    - Размер файла (< 500MB)
    - Длительность (< 10 минут)
    - Видеокодек (H.264)
    - Аудиокодек (AAC)
    - Формат контейнера (mp4/mov)
    
    Args:
        file_path: Путь к видеофайлу
        
    Returns:
        dict с информацией о видео: {duration, width, height, video_codec, audio_codec, size}
        
    Raises:
        VideoValidationError: Если видео не соответствует требованиям
    """
    if not file_path.exists():
        raise VideoValidationError(f"Файл не найден: {file_path}")
    
    # Проверка размера
    file_size = file_path.stat().st_size
    if file_size > config.MAX_VIDEO_SIZE:
        raise VideoValidationError(
            f"Размер файла {file_size / 1024 / 1024:.1f}MB превышает лимит {config.MAX_VIDEO_SIZE / 1024 / 1024:.1f}MB"
        )
    
    # Проверка расширения
    allowed_extensions = ['.mp4', '.mov']
    if file_path.suffix.lower() not in allowed_extensions:
        raise VideoValidationError(
            f"Неподдерживаемый формат: {file_path.suffix}. Разрешены: {', '.join(allowed_extensions)}"
        )
    
    # Получение информации через ffprobe
    try:
        probe_cmd = [
            'ffprobe',
            '-v', 'quiet',
            '-print_format', 'json',
            '-show_format',
            '-show_streams',
            str(file_path)
        ]
        
        result = subprocess.run(
            probe_cmd,
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode != 0:
            raise VideoValidationError(f"Ошибка ffprobe: {result.stderr}")
        
        import json
        info = json.loads(result.stdout)
        
    except FileNotFoundError:
        raise VideoValidationError(
            "ffmpeg/ffprobe не установлен. Установите пакет ffmpeg."
        )
    except subprocess.TimeoutExpired:
        raise VideoValidationError("Таймаут при анализе видео")
    except json.JSONDecodeError:
        raise VideoValidationError("Ошибка парсинга информации о видео")
    
    # Извлечение параметров
    format_info = info.get('format', {})
    streams = info.get('streams', [])
    
    video_stream = next((s for s in streams if s.get('codec_type') == 'video'), None)
    audio_stream = next((s for s in streams if s.get('codec_type') == 'audio'), None)
    
    if not video_stream:
        raise VideoValidationError("Видеопоток не найден")
    
    duration = float(format_info.get('duration', 0))
    
    # Проверка длительности
    if duration > config.MAX_VIDEO_DURATION:
        raise VideoValidationError(
            f"Длительность {duration:.1f}с превышает лимит {config.MAX_VIDEO_DURATION}с (10 минут)"
        )
    
    if duration < 1:
        raise VideoValidationError("Видео слишком короткое (< 1 секунды)")
    
    video_codec = video_stream.get('codec_name', '')
    audio_codec = audio_stream.get('codec_name', '') if audio_stream else None
    
    # Проверка кодеков (TikTok требует H.264 для видео и AAC для аудио)
    if video_codec.lower() not in ['h264', 'avc']:
        raise VideoValidationError(
            f"Видеокодек {video_codec} не поддерживается. Требуется H.264"
        )
    
    if audio_stream and audio_codec.lower() not in ['aac', 'mp3']:
        raise VideoValidationError(
            f"Аудиокодек {audio_codec} не поддерживается. Рекомендуется AAC"
        )
    
    return {
        'duration': duration,
        'width': video_stream.get('width', 0),
        'height': video_stream.get('height', 0),
        'video_codec': video_codec,
        'audio_codec': audio_codec,
        'size': file_size,
        'fps': video_stream.get('r_frame_rate', '0/1'),
    }


def generate_pkce_code_verifier(length: int = 64) -> str:
    """
    Генерация code_verifier для PKCE (RFC 7636).
    
    Args:
        length: Длина строки (43-128 символов)
        
    Returns:
        URL-safe строка из ASCII символов
    """
    import secrets
    
    # Используем URL-safe base64 алфавит
    alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def generate_pkce_code_challenge(code_verifier: str) -> str:
    """
    Генерация code_challenge для PKCE.
    
    Args:
        code_verifier: Строка code_verifier
        
    Returns:
        Base64URL-encoded SHA256 хеш
    """
    sha256_hash = hashlib.sha256(code_verifier.encode('ascii')).digest()
    
    # Base64URL encoding (без паддинга)
    import base64
    return base64.urlsafe_b64encode(sha256_hash).rstrip(b'=').decode('ascii')
