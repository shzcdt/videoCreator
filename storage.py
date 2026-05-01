"""
Хранение данных: SQLite база для токенов, маппинга видео и состояний.
"""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import config
from utils import setup_logger, mask_sensitive_data

logger = setup_logger(__name__)


class Database:
    """
    Класс для работы с SQLite базой данных.
    
    Таблицы:
    - users: OAuth токены пользователей
    - videos: Маппинг Telegram -> TikTok видео
    - comment_states: Состояния для ответов на комментарии
    """
    
    def __init__(self, db_path: str = config.DATABASE_PATH):
        self.db_path = Path(db_path)
        self._lock = asyncio.Lock()
        self._init_db()
    
    def _get_connection(self) -> sqlite3.Connection:
        """Получение соединения с БД."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn
    
    def _init_db(self):
        """Инициализация схемы БД."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Таблица пользователей с OAuth токенами
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS users (
                    tg_user_id INTEGER PRIMARY KEY,
                    tiktok_open_id TEXT NOT NULL,
                    access_token TEXT NOT NULL,
                    refresh_token TEXT NOT NULL,
                    token_expires_at INTEGER NOT NULL,
                    scope TEXT NOT NULL,
                    created_at INTEGER DEFAULT (strftime('%s', 'now')),
                    updated_at INTEGER DEFAULT (strftime('%s', 'now'))
                )
            ''')
            
            # Таблица загруженных видео
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_user_id INTEGER NOT NULL,
                    tg_message_id INTEGER,
                    tiktok_video_id TEXT NOT NULL,
                    tiktok_publish_id TEXT,
                    description TEXT,
                    privacy_level TEXT DEFAULT 'PUBLIC_TO_EVERYONE',
                    status TEXT DEFAULT 'uploading',
                    upload_initiated_at INTEGER,
                    published_at INTEGER,
                    created_at INTEGER DEFAULT (strftime('%s', 'now')),
                    FOREIGN KEY (tg_user_id) REFERENCES users(tg_user_id)
                )
            ''')
            
            # Индекс для быстрого поиска по пользователю
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_videos_user 
                ON videos(tg_user_id)
            ''')
            
            # Таблица состояний для ответов на комментарии
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS comment_states (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tg_user_id INTEGER NOT NULL,
                    tiktok_video_id TEXT NOT NULL,
                    parent_comment_id TEXT NOT NULL,
                    parent_comment_text TEXT,
                    commentor_name TEXT,
                    created_at INTEGER DEFAULT (strftime('%s', 'now')),
                    FOREIGN KEY (tg_user_id) REFERENCES users(tg_user_id)
                )
            ''')
            
            # Таблица кэша статистики
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS analytics_cache (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tiktok_video_id TEXT NOT NULL,
                    tg_user_id INTEGER NOT NULL,
                    metrics_json TEXT NOT NULL,
                    fetched_at INTEGER DEFAULT (strftime('%s', 'now')),
                    UNIQUE(tiktok_video_id, tg_user_id)
                )
            ''')
            
            conn.commit()
        
        logger.info(f"База данных инициализирована: {self.db_path}")
    
    # ========== МЕТОДЫ ДЛЯ USERS ==========
    
    async def save_user_tokens(
        self,
        tg_user_id: int,
        tiktok_open_id: str,
        access_token: str,
        refresh_token: str,
        expires_in: int,
        scope: str
    ):
        """Сохранение OAuth токенов пользователя."""
        expires_at = int(datetime.now().timestamp()) + expires_in
        
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT OR REPLACE INTO users 
                    (tg_user_id, tiktok_open_id, access_token, refresh_token, token_expires_at, scope, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, strftime('%s', 'now'))
                ''', (tg_user_id, tiktok_open_id, access_token, refresh_token, expires_at, scope))
                conn.commit()
        
        logger.info(
            f"Токены сохранены для пользователя {tg_user_id}. "
            f"Access token: {mask_sensitive_data(access_token)}, "
            f"Expires: {datetime.fromtimestamp(expires_at).isoformat()}"
        )
    
    async def get_user_tokens(self, tg_user_id: int) -> Optional[dict[str, Any]]:
        """Получение токенов пользователя."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT tg_user_id, tiktok_open_id, access_token, refresh_token, 
                       token_expires_at, scope, created_at, updated_at
                FROM users WHERE tg_user_id = ?
            ''', (tg_user_id,))
            
            row = cursor.fetchone()
            
            if row:
                return dict(row)
            return None
    
    async def delete_user(self, tg_user_id: int):
        """Удаление пользователя и всех связанных данных."""
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('DELETE FROM users WHERE tg_user_id = ?', (tg_user_id,))
                cursor.execute('DELETE FROM videos WHERE tg_user_id = ?', (tg_user_id,))
                cursor.execute('DELETE FROM comment_states WHERE tg_user_id = ?', (tg_user_id,))
                conn.commit()
        
        logger.info(f"Пользователь {tg_user_id} удалён из БД")
    
    async def is_token_expired(self, tg_user_id: int, buffer_minutes: int = 5) -> bool:
        """
        Проверка истечения токена с буфером.
        
        Args:
            tg_user_id: ID пользователя в Telegram
            buffer_minutes: Буфер в минутах до фактического истечения
            
        Returns:
            True если токен истёк или скоро истечёт
        """
        tokens = await self.get_user_tokens(tg_user_id)
        if not tokens:
            return True
        
        expires_at = tokens['token_expires_at']
        now = datetime.now().timestamp()
        buffer_seconds = buffer_minutes * 60
        
        return (expires_at - now) < buffer_seconds
    
    # ========== МЕТОДЫ ДЛЯ VIDEOS ==========
    
    async def save_video(
        self,
        tg_user_id: int,
        tiktok_video_id: str,
        description: str = "",
        privacy_level: str = "PUBLIC_TO_EVERYONE",
        tg_message_id: Optional[int] = None
    ) -> int:
        """Сохранение информации о загруженном видео."""
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO videos 
                    (tg_user_id, tiktok_video_id, tg_message_id, description, privacy_level, 
                     status, upload_initiated_at)
                    VALUES (?, ?, ?, ?, ?, 'uploading', strftime('%s', 'now'))
                ''', (tg_user_id, tiktok_video_id, tg_message_id, description, privacy_level))
                conn.commit()
                return cursor.lastrowid
        
        logger.info(f"Видео {tiktok_video_id} сохранено для пользователя {tg_user_id}")
    
    async def update_video_status(
        self,
        tiktok_video_id: str,
        status: str,
        publish_id: Optional[str] = None
    ):
        """Обновление статуса видео."""
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                if publish_id:
                    cursor.execute('''
                        UPDATE videos 
                        SET status = ?, tiktok_publish_id = ?, published_at = strftime('%s', 'now')
                        WHERE tiktok_video_id = ?
                    ''', (status, publish_id, tiktok_video_id))
                else:
                    cursor.execute('''
                        UPDATE videos SET status = ? WHERE tiktok_video_id = ?
                    ''', (status, tiktok_video_id))
                
                conn.commit()
        
        logger.info(f"Статус видео {tiktok_video_id} обновлён: {status}")
    
    async def get_video_by_tiktok_id(self, tiktok_video_id: str) -> Optional[dict[str, Any]]:
        """Получение информации о видео по TikTok ID."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT * FROM videos WHERE tiktok_video_id = ?
            ''', (tiktok_video_id,))
            
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None
    
    async def get_user_videos(self, tg_user_id: int, limit: int = 20) -> list[dict[str, Any]]:
        """Получение списка видео пользователя."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT * FROM videos 
                WHERE tg_user_id = ? 
                ORDER BY created_at DESC 
                LIMIT ?
            ''', (tg_user_id, limit))
            
            return [dict(row) for row in cursor.fetchall()]
    
    # ========== МЕТОДЫ ДЛЯ COMMENT STATES ==========
    
    async def save_comment_state(
        self,
        tg_user_id: int,
        tiktok_video_id: str,
        parent_comment_id: str,
        parent_comment_text: str,
        commentor_name: str
    ) -> int:
        """Сохранение состояния для ответа на комментарий."""
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO comment_states 
                    (tg_user_id, tiktok_video_id, parent_comment_id, parent_comment_text, commentor_name)
                    VALUES (?, ?, ?, ?, ?)
                ''', (tg_user_id, tiktok_video_id, parent_comment_id, parent_comment_text, commentor_name))
                conn.commit()
                return cursor.lastrowid
        
        logger.info(f"Состояние комментария {parent_comment_id} сохранено для пользователя {tg_user_id}")
    
    async def get_comment_state(self, tg_user_id: int) -> Optional[dict[str, Any]]:
        """Получение последнего состояния комментария для пользователя."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT * FROM comment_states 
                WHERE tg_user_id = ? 
                ORDER BY created_at DESC 
                LIMIT 1
            ''', (tg_user_id,))
            
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None
    
    async def clear_comment_state(self, tg_user_id: int):
        """Очистка состояния комментария после отправки ответа."""
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('DELETE FROM comment_states WHERE tg_user_id = ?', (tg_user_id,))
                conn.commit()
        
        logger.debug(f"Состояние комментария очищено для пользователя {tg_user_id}")
    
    # ========== МЕТОДЫ ДЛЯ ANALYTICS CACHE ==========
    
    async def save_analytics_cache(
        self,
        tiktok_video_id: str,
        tg_user_id: int,
        metrics: dict[str, Any]
    ):
        """Сохранение кэша статистики."""
        async with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT OR REPLACE INTO analytics_cache 
                    (tiktok_video_id, tg_user_id, metrics_json, fetched_at)
                    VALUES (?, ?, ?, strftime('%s', 'now'))
                ''', (tiktok_video_id, tg_user_id, json.dumps(metrics)))
                conn.commit()
    
    async def get_analytics_cache(
        self,
        tiktok_video_id: str,
        tg_user_id: int,
        max_age_seconds: int = 300
    ) -> Optional[dict[str, Any]]:
        """
        Получение кэшированной статистики.
        
        Args:
            tiktok_video_id: ID видео в TikTok
            tg_user_id: ID пользователя в Telegram
            max_age_seconds: Максимальный возраст кэша в секундах
            
        Returns:
            dict с метриками или None если кэш устарел/отсутствует
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT metrics_json, fetched_at FROM analytics_cache 
                WHERE tiktok_video_id = ? AND tg_user_id = ?
            ''', (tiktok_video_id, tg_user_id))
            
            row = cursor.fetchone()
            if row:
                fetched_at = row['fetched_at']
                now = datetime.now().timestamp()
                
                if (now - fetched_at) <= max_age_seconds:
                    return json.loads(row['metrics_json'])
            
            return None
