"""
TikTok API клиент.
Реализация OAuth 2.0 + PKCE, загрузка видео, статистика, комментарии.
Все запросы к официальному TikTok Open API v2.
"""

import asyncio
import base64
import hashlib
import secrets
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

import config
from storage import Database
from utils import setup_logger, mask_sensitive_data, retry_with_exponential_backoff, generate_pkce_code_verifier, generate_pkce_code_challenge

logger = setup_logger(__name__)


class TikTokAPIError(Exception):
    """Исключение при ошибке TikTok API."""
    def __init__(self, message: str, status_code: Optional[int] = None, error_code: Optional[str] = None):
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(self.message)


class TikTokClient:
    """
    Клиент для работы с TikTok Open API v2.
    
    Реализует:
    - OAuth 2.0 Authorization Code Flow с PKCE
    - Автоматическое обновление токенов
    - Загрузку видео (chunked upload для больших файлов)
    - Публикацию видео
    - Получение статистики
    - Работу с комментариями
    """
    
    def __init__(self, db: Database):
        self.db = db
        self.client_id = config.TIKTOK_CLIENT_ID
        self.client_secret = config.TIKTOK_CLIENT_SECRET
        self.redirect_uri = config.TIKTOK_REDIRECT_URI
        self.scopes = config.TIKTOK_SCOPES
        self.base_url = config.TIKTOK_API_BASE_URL
        
        # HTTP клиент с настройками
        self.http_client = httpx.AsyncClient(
            timeout=config.API_TIMEOUT,
            headers={
                'User-Agent': 'TikTokBot/1.0 (Python)',
            }
        )
    
    async def close(self):
        """Закрытие HTTP клиента."""
        await self.http_client.aclose()
    
    # ========== OAUTH 2.0 + PKCE ==========
    
    def generate_auth_url(self, state: str) -> tuple[str, str, str]:
        """
        Генерация URL для авторизации пользователя.
        
        Args:
            state: Уникальный идентификатор состояния (для защиты от CSRF)
            
        Returns:
            Кортеж (auth_url, code_verifier, state)
        """
        # Генерация PKCE параметров
        code_verifier = generate_pkce_code_verifier()
        code_challenge = generate_pkce_code_challenge(code_verifier)
        
        # Параметры запроса
        params = {
            'client_key': self.client_id,
            'redirect_uri': self.redirect_uri,
            'scope': ' '.join(self.scopes),
            'response_type': 'code',
            'state': state,
            'code_challenge': code_challenge,
            'code_challenge_method': 'S256',
        }
        
        auth_url = f"{config.TIKTOК_OAUTH_URL}?{urlencode(params)}"
        
        logger.info(f"Сгенерирован auth URL для state={state}")
        logger.debug(f"Code verifier: {mask_sensitive_data(code_verifier)}")
        
        return auth_url, code_verifier, state
    
    @retry_with_exponential_backoff()
    async def exchange_code_for_token(
        self, 
        code: str, 
        code_verifier: str
    ) -> dict[str, Any]:
        """
        Обмен authorization code на access token.
        
        Args:
            code: Authorization code от TikTok
            code_verifier: Исходный code_verifier для PKCE
            
        Returns:
            dict с токенами: {access_token, refresh_token, expires_in, open_id, scope}
            
        Raises:
            TikTokAPIError: При ошибке обмена
        """
        url = config.TIKTOK_TOKEN_URL
        
        data = {
            'client_key': self.client_id,
            'client_secret': self.client_secret,
            'code': code,
            'grant_type': 'authorization_code',
            'redirect_uri': self.redirect_uri,
            'code_verifier': code_verifier,
        }
        
        logger.info("Обмен code на token...")
        logger.debug(f"Code: {mask_sensitive_data(code)}")
        
        response = await self.http_client.post(url, data=data)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка получения токена: {error_data.get('error_description', 'Unknown error')}",
                status_code=response.status_code,
                error_code=error_data.get('error', 'unknown')
            )
        
        token_data = response.json()
        
        # Маскируем токены в логах
        logger.info(
            f"Токен получен. Access: {mask_sensitive_data(token_data.get('access_token', ''))}, "
            f"Expires in: {token_data.get('expires_in')}с"
        )
        
        return {
            'access_token': token_data['access_token'],
            'refresh_token': token_data['refresh_token'],
            'expires_in': token_data['expires_in'],
            'open_id': token_data['open_id'],
            'scope': token_data.get('scope', ''),
        }
    
    @retry_with_exponential_backoff()
    async def refresh_access_token(self, refresh_token: str) -> dict[str, Any]:
        """
        Обновление access token через refresh token.
        
        Args:
            refresh_token: Refresh token пользователя
            
        Returns:
            dict с новыми токенами
        """
        url = config.TIKTOK_TOKEN_URL
        
        data = {
            'client_key': self.client_id,
            'client_secret': self.client_secret,
            'grant_type': 'refresh_token',
            'refresh_token': refresh_token,
        }
        
        logger.info("Обновление access token...")
        logger.debug(f"Refresh token: {mask_sensitive_data(refresh_token)}")
        
        response = await self.http_client.post(url, data=data)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка обновления токена: {error_data.get('error_description', 'Unknown error')}",
                status_code=response.status_code,
                error_code=error_data.get('error', 'unknown')
            )
        
        token_data = response.json()
        
        logger.info(
            f"Токен обновлён. Access: {mask_sensitive_data(token_data.get('access_token', ''))}"
        )
        
        return {
            'access_token': token_data['access_token'],
            'refresh_token': token_data.get('refresh_token', refresh_token),
            'expires_in': token_data['expires_in'],
            'open_id': token_data['open_id'],
            'scope': token_data.get('scope', ''),
        }
    
    async def get_valid_token(self, tg_user_id: int) -> str:
        """
        Получение валидного access token для пользователя.
        Автоматически обновляет токен если он истёк.
        
        Args:
            tg_user_id: ID пользователя в Telegram
            
        Returns:
            Валидный access token
            
        Raises:
            TikTokAPIError: Если нет токенов или не удалось обновить
        """
        tokens = await self.db.get_user_tokens(tg_user_id)
        
        if not tokens:
            raise TikTokAPIError("Пользователь не авторизован в TikTok")
        
        # Проверка истечения токена
        if await self.db.is_token_expired(tg_user_id):
            logger.info(f"Токен пользователя {tg_user_id} истёк, обновляем...")
            
            try:
                new_tokens = await self.refresh_access_token(tokens['refresh_token'])
                
                # Сохраняем новые токены
                await self.db.save_user_tokens(
                    tg_user_id=tg_user_id,
                    tiktok_open_id=tokens['tiktok_open_id'],
                    access_token=new_tokens['access_token'],
                    refresh_token=new_tokens['refresh_token'],
                    expires_in=new_tokens['expires_in'],
                    scope=new_tokens.get('scope', ' '.join(self.scopes))
                )
                
                return new_tokens['access_token']
                
            except TikTokAPIError as e:
                logger.error(f"Не удалось обновить токен: {e}")
                raise TikTokAPIError("Сессия TikTok истекла, требуется повторная авторизация")
        
        return tokens['access_token']
    
    # ========== ЗАГРУЗКА ВИДЕО ==========
    
    @retry_with_exponential_backoff()
    async def initiate_upload(self, access_token: str, file_size: int) -> dict[str, Any]:
        """
        Инициализация загрузки видео.
        
        Args:
            access_token: Access token пользователя
            file_size: Размер файла в байтах
            
        Returns:
            dict с upload_url и video_id
        """
        url = f"{self.base_url}/video/upload/"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json; charset=utf-8',
        }
        
        body = {
            'post_info': {
                'title': '',
                'privacy_level': 'PUBLIC_TO_EVERYONE',
                'disable_duet': False,
                'disable_comment': False,
                'disable_stitch': False,
            },
            'source_info': {
                'source': 'FILE_UPLOAD',
                'video_size': file_size,
                'chunk_size': file_size,  # Для простоты загружаем одним чанком
                'total_chunk_count': 1,
            },
        }
        
        logger.info(f"Инициализация загрузки видео ({file_size} байт)")
        
        response = await self.http_client.post(url, headers=headers, json=body)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка инициализации загрузки: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
                error_code=error_data.get('error', {}).get('code', 'unknown')
            )
        
        data = response.json()
        upload_info = data.get('data', {})
        
        video_id = upload_info.get('id')
        upload_url = upload_info.get('upload_url')
        
        if not video_id or not upload_url:
            raise TikTokAPIError("Ответ API не содержит video_id или upload_url")
        
        logger.info(f"Загрузка инициирована. Video ID: {video_id}")
        
        return {
            'video_id': video_id,
            'upload_url': upload_url,
        }
    
    @retry_with_exponential_backoff()
    async def upload_video_chunk(
        self, 
        upload_url: str, 
        video_bytes: bytes,
        content_range: str
    ) -> bool:
        """
        Загрузка чанка видео.
        
        Args:
            upload_url: URL для загрузки (получен из initiate_upload)
            video_bytes: Байты видео
            content_range: Заголовок Content-Range
            
        Returns:
            True если успешно
        """
        headers = {
            'Content-Type': 'video/mp4',
            'Content-Range': content_range,
        }
        
        logger.debug(f"Загрузка чанка: {content_range}")
        
        response = await self.http_client.put(upload_url, content=video_bytes, headers=headers)
        
        if response.status_code not in (200, 204):
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка загрузки видео: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
            )
        
        return True
    
    @retry_with_exponential_backoff()
    async def publish_video(
        self,
        access_token: str,
        video_id: str,
        description: str,
        privacy_level: str = "PUBLIC_TO_EVERYONE",
        disable_comment: bool = False,
        disable_duet: bool = False,
        disable_stitch: bool = False,
    ) -> dict[str, Any]:
        """
        Публикация загруженного видео.
        
        Args:
            access_token: Access token пользователя
            video_id: ID видео (получен из initiate_upload)
            description: Описание видео (до 150 символов)
            privacy_level: Уровень приватности
            disable_comment: Запретить комментарии
            disable_duet: Запретить дуэты
            disable_stitch: Запретить stitch
            
        Returns:
            dict с publish_id и статусом
        """
        url = f"{self.base_url}/video/publish/"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json; charset=utf-8',
        }
        
        body = {
            'post_info': {
                'title': description[:150],  # Ограничение TikTok
                'privacy_level': privacy_level,
                'disable_duet': disable_duet,
                'disable_comment': disable_comment,
                'disable_stitch': disable_stitch,
            },
            'publish_id': video_id,  # Используем video_id как publish_id
        }
        
        logger.info(f"Публикация видео {video_id}. Описание: {description[:30]}...")
        
        response = await self.http_client.post(url, headers=headers, json=body)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка публикации: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
                error_code=error_data.get('error', {}).get('code', 'unknown')
            )
        
        data = response.json()
        publish_data = data.get('data', {})
        
        logger.info(f"Видео отправлено на публикацию. Publish ID: {publish_data.get('id')}")
        
        return {
            'publish_id': publish_data.get('id'),
            'status': publish_data.get('status', 'pending'),
        }
    
    async def check_publish_status(
        self,
        access_token: str,
        publish_id: str,
        max_attempts: int = 30,
        initial_delay: float = 2.0
    ) -> dict[str, Any]:
        """
        Проверка статуса публикации с экспоненциальной задержкой.
        
        TikTok обрабатывает видео асинхронно. Этот метод опрашивает статус
        до тех пор, пока видео не будет опубликовано или не произойдёт ошибка.
        
        Args:
            access_token: Access token пользователя
            publish_id: ID публикации
            max_attempts: Максимальное количество попыток
            initial_delay: Начальная задержка между попытками (секунды)
            
        Returns:
            dict со статусом и информацией о видео
        """
        url = f"{self.base_url}/video/status/?publish_id={publish_id}"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
        }
        
        for attempt in range(max_attempts):
            logger.info(f"Проверка статуса публикации {publish_id}. Попытка {attempt + 1}/{max_attempts}")
            
            response = await self.http_client.get(url, headers=headers)
            
            if response.status_code != 200:
                error_data = response.json() if response.content else {}
                logger.warning(f"Ошибка проверки статуса: {error_data}")
            else:
                data = response.json()
                video_data = data.get('data', {})
                status = video_data.get('status', 'unknown')
                
                logger.info(f"Статус публикации: {status}")
                
                if status == 'PUBLISHED':
                    return {
                        'status': 'published',
                        'video_id': video_data.get('id'),
                        'share_url': video_data.get('share_url'),
                        'cover_image_url': video_data.get('cover_image_url'),
                    }
                elif status == 'FAILED':
                    raise TikTokAPIError(
                        f"Публикация не удалась: {video_data.get('failure_reason', 'Unknown error')}"
                    )
                elif status in ('PROCESSING', 'PENDING'):
                    # Экспоненциальная задержка
                    delay = initial_delay * (2 ** min(attempt, 5))  # Максимум 32x задержка
                    await asyncio.sleep(delay)
                    continue
            
            # Если это последняя попытка
            if attempt == max_attempts - 1:
                return {
                    'status': 'processing',
                    'message': 'Видео всё ещё обрабатывается',
                }
        
        return {'status': 'timeout', 'message': 'Превышено время ожидания публикации'}
    
    async def upload_and_publish(
        self,
        tg_user_id: int,
        video_bytes: bytes,
        description: str,
        privacy_level: str = "PUBLIC_TO_EVERYONE"
    ) -> dict[str, Any]:
        """
        Полный цикл загрузки и публикации видео.
        
        Args:
            tg_user_id: ID пользователя в Telegram
            video_bytes: Байты видеофайла
            description: Описание видео
            privacy_level: Уровень приватности
            
        Returns:
            dict с результатом: {video_id, publish_id, status, share_url}
        """
        # Получаем токен
        access_token = await self.get_valid_token(tg_user_id)
        
        file_size = len(video_bytes)
        
        # 1. Инициализация загрузки
        upload_info = await self.initiate_upload(access_token, file_size)
        video_id = upload_info['video_id']
        upload_url = upload_info['upload_url']
        
        # 2. Загрузка видео (одним чанком для файлов < 500MB)
        content_range = f"bytes 0-{file_size - 1}/{file_size}"
        await self.upload_video_chunk(upload_url, video_bytes, content_range)
        
        logger.info(f"Видео загружено. ID: {video_id}")
        
        # 3. Публикация
        publish_result = await self.publish_video(
            access_token=access_token,
            video_id=video_id,
            description=description,
            privacy_level=privacy_level,
        )
        
        publish_id = publish_result['publish_id']
        
        # 4. Ожидание публикации
        final_status = await self.check_publish_status(access_token, publish_id)
        
        return {
            'video_id': video_id,
            'publish_id': publish_id,
            **final_status,
        }
    
    # ========== СТАТИСТИКА ==========
    
    @retry_with_exponential_backoff()
    async def get_video_analytics(
        self,
        access_token: str,
        video_id: str,
        fields: list[str] = None
    ) -> dict[str, Any]:
        """
        Получение статистики по видео.
        
        Args:
            access_token: Access token пользователя
            video_id: ID видео в TikTok
            fields: Список метрик для получения
            
        Returns:
            dict с метриками: views, likes, shares, comments, profile_visits
        """
        if fields is None:
            fields = ['view_count', 'like_count', 'share_count', 'comment_count', 'profile_visit_count']
        
        url = f"{self.base_url}/video/analytics/metrics/"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json; charset=utf-8',
        }
        
        params = {
            'video_id': video_id,
            'fields': ','.join(fields),
        }
        
        logger.info(f"Получение статистики для видео {video_id}")
        
        response = await self.http_client.get(url, headers=headers, params=params)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка получения статистики: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
            )
        
        data = response.json()
        metrics = data.get('data', {})
        
        # Преобразуем в удобный формат
        result = {
            'views': metrics.get('view_count', 0),
            'likes': metrics.get('like_count', 0),
            'shares': metrics.get('share_count', 0),
            'comments': metrics.get('comment_count', 0),
            'profile_visits': metrics.get('profile_visit_count', 0),
        }
        
        logger.info(
            f"Статистика для {video_id}: "
            f"views={result['views']}, likes={result['likes']}, "
            f"comments={result['comments']}"
        )
        
        return result
    
    # ========== КОММЕНТАРИИ ==========
    
    @retry_with_exponential_backoff()
    async def get_comments(
        self,
        access_token: str,
        video_id: str,
        limit: int = 20,
        cursor: str = None
    ) -> dict[str, Any]:
        """
        Получение списка комментариев к видео.
        
        Args:
            access_token: Access token пользователя
            video_id: ID видео в TikTok
            limit: Количество комментариев (макс. 20)
            cursor: Курсор для пагинации
            
        Returns:
            dict с комментариями и курсором для следующей страницы
        """
        url = f"{self.base_url}/video/comment/list/"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json; charset=utf-8',
        }
        
        params = {
            'video_id': video_id,
            'limit': min(limit, 20),
        }
        
        if cursor:
            params['cursor'] = cursor
        
        logger.info(f"Получение комментариев для видео {video_id}")
        
        response = await self.http_client.get(url, headers=headers, params=params)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка получения комментариев: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
            )
        
        data = response.json()
        comments_data = data.get('data', {})
        
        comments = []
        for comment in comments_data.get('comments', []):
            comments.append({
                'id': comment.get('id'),
                'text': comment.get('text'),
                'user': {
                    'id': comment.get('user', {}).get('id'),
                    'display_name': comment.get('user', {}).get('display_name'),
                    'avatar_url': comment.get('user', {}).get('avatar_url'),
                },
                'like_count': comment.get('like_count', 0),
                'reply_count': comment.get('reply_count', 0),
                'create_time': comment.get('create_time'),
            })
        
        return {
            'comments': comments,
            'cursor': comments_data.get('cursor'),
            'has_more': comments_data.get('has_more', False),
            'total': comments_data.get('total', 0),
        }
    
    @retry_with_exponential_backoff()
    async def reply_to_comment(
        self,
        access_token: str,
        video_id: str,
        parent_comment_id: str,
        reply_text: str
    ) -> dict[str, Any]:
        """
        Ответ на комментарий.
        
        Args:
            access_token: Access token пользователя
            video_id: ID видео в TikTok
            parent_comment_id: ID родительского комментария
            reply_text: Текст ответа
            
        Returns:
            dict с информацией о созданном комментарии
        """
        url = f"{self.base_url}/video/comment/reply/"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json; charset=utf-8',
        }
        
        body = {
            'video_id': video_id,
            'parent_comment_id': parent_comment_id,
            'text': reply_text[:150],  # Ограничение TikTok
        }
        
        logger.info(f"Ответ на комментарий {parent_comment_id} в видео {video_id}")
        
        response = await self.http_client.post(url, headers=headers, json=body)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка отправки ответа: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
            )
        
        data = response.json()
        comment_data = data.get('data', {})
        
        logger.info(f"Ответ отправлен. Comment ID: {comment_data.get('id')}")
        
        return {
            'id': comment_data.get('id'),
            'text': comment_data.get('text'),
            'create_time': comment_data.get('create_time'),
        }
    
    @retry_with_exponential_backoff()
    async def delete_comment(
        self,
        access_token: str,
        video_id: str,
        comment_id: str
    ) -> bool:
        """
        Удаление комментария.
        
        Args:
            access_token: Access token пользователя
            video_id: ID видео в TikTok
            comment_id: ID комментария для удаления
            
        Returns:
            True если успешно
        """
        url = f"{self.base_url}/video/comment/delete/"
        
        headers = {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json; charset=utf-8',
        }
        
        body = {
            'video_id': video_id,
            'comment_id': comment_id,
        }
        
        logger.info(f"Удаление комментария {comment_id}")
        
        response = await self.http_client.post(url, headers=headers, json=body)
        
        if response.status_code != 200:
            error_data = response.json() if response.content else {}
            raise TikTokAPIError(
                f"Ошибка удаления комментария: {error_data.get('error', {}).get('message', 'Unknown error')}",
                status_code=response.status_code,
            )
        
        return True
