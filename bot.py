"""
Telegram бот для загрузки видео в TikTok.
Использует aiogram 3.x для асинхронной работы.
"""

import asyncio
import os
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    Message,
)

import config
from storage import Database
from tiktok_api import TikTokClient, TikTokAPIError
from utils import setup_logger, validate_video, VideoValidationError

# Инициализация логгера
logger = setup_logger(__name__)

# Инициализация компонентов
bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
dp = Dispatcher()
db = Database()
tiktok_client = TikTokClient(db)

# Роутер для основных хендлеров
router = Router()
dp.include_router(router)


# ========== СОСТОЯНИЯ FSM ==========

class UploadVideoState(StatesGroup):
    """Состояния для процесса загрузки видео."""
    waiting_for_description = State()  # Ожидание описания к видео
    uploading = State()  # Процесс загрузки


class ReplyCommentState(StatesGroup):
    """Состояния для ответа на комментарий."""
    waiting_for_reply = State()  # Ожидание текста ответа


# ========== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ==========

def get_auth_keyboard(state: str) -> InlineKeyboardMarkup:
    """Клавиатура с кнопкой авторизации."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🔐 Авторизоваться в TikTok",
            url=f"https://www.tiktok.com/v2/auth/authorize/?client_key={config.TIKTOK_CLIENT_ID}&redirect_uri={config.TIKTOK_REDIRECT_URI}&scope={' '.join(config.TIKTOK_SCOPES)}&response_type=code&state={state}&code_challenge_method=S256"
        )]
    ])


def get_video_actions_keyboard(video_id: str) -> InlineKeyboardMarkup:
    """Клавиатура действий с видео."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data=f"stats:{video_id}")],
        [InlineKeyboardButton(text="💬 Комментарии", callback_data=f"comments:{video_id}")],
        [InlineKeyboardButton(text="🔗 Поделиться", callback_data=f"share:{video_id}")],
    ])


def get_comments_keyboard(video_id: str, comments: list) -> InlineKeyboardMarkup:
    """Клавиатура со списком комментариев."""
    buttons = []
    for comment in comments[:5]:  # Показываем до 5 комментариев
        buttons.append([InlineKeyboardButton(
            text=f"💬 {comment['user']['display_name']}: {comment['text'][:30]}...",
            callback_data=f"reply_comment:{video_id}:{comment['id']}"
        )])
    
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"back_to_video:{video_id}")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def check_user_authorized(tg_user_id: int) -> bool:
    """Проверка авторизации пользователя в TikTok."""
    tokens = await db.get_user_tokens(tg_user_id)
    return tokens is not None


# ========== ХЕНДЛЕРЫ ==========

@router.message(CommandStart())
async def cmd_start(message: Message):
    """Обработчик команды /start."""
    tg_user_id = message.from_user.id
    
    logger.info(f"Пользователь {tg_user_id} запустил бота")
    
    authorized = await check_user_authorized(tg_user_id)
    
    if authorized:
        text = (
            f"👋 Привет, {message.from_user.first_name}!\n\n"
            "Вы уже авторизованы в TikTok.\n\n"
            "📹 Отправьте мне видео (mp4/mov, до 10 минут), "
            "и я опубликую его в вашем TikTok аккаунте.\n\n"
            "Команды:\n"
            "/videos - Мои загруженные видео\n"
            "/auth - Переподключить TikTok аккаунт\n"
            "/help - Помощь"
        )
    else:
        # Генерируем state для OAuth
        state = str(uuid4())
        
        # Сохраняем state во временное хранилище (в реальном проекте лучше использовать Redis)
        # Для простоты используем FSM context
        await message.bot.send_message(
            chat_id=message.chat.id,
            text=(
                f"👋 Привет, {message.from_user.first_name}!\n\n"
                "Для работы бота необходимо авторизоваться в TikTok.\n\n"
                "Нажмите кнопку ниже, чтобы перейти на страницу авторизации.\n"
                "После успешной авторизации вернитесь в бот и отправьте команду /start ещё раз."
            ),
            reply_markup=get_auth_keyboard(state)
        )
        return
    
    await message.answer(text)


@router.message(Command("auth"))
async def cmd_auth(message: Message):
    """Обработчик команды /auth - начало OAuth потока."""
    tg_user_id = message.from_user.id
    state = str(uuid4())
    
    # Сохраняем code_verifier для последующего обмена
    # В реальном проекте нужно хранить в БД или Redis с TTL
    from utils import generate_pkce_code_verifier, generate_pkce_code_challenge
    code_verifier = generate_pkce_code_verifier()
    
    # Временно сохраняем в FSM (для демонстрации)
    async with bot.storage.lock:
        await bot.storage.set_data(
            chat_id=tg_user_id,
            user_id=tg_user_id,
            data={'oauth_state': state, 'code_verifier': code_verifier}
        )
    
    auth_url = (
        f"{config.TIKTOK_OAUTH_URL}"
        f"?client_key={config.TIKTOK_CLIENT_ID}"
        f"&redirect_uri={config.TIKTOK_REDIRECT_URI}"
        f"&scope={'%20'.join(config.TIKTOK_SCOPES)}"
        f"&response_type=code"
        f"&state={state}"
        f"&code_challenge={generate_pkce_code_challenge(code_verifier)}"
        f"&code_challenge_method=S256"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔐 Авторизоваться в TikTok", url=auth_url)]
    ])
    
    await message.answer(
        text=(
            "🔐 Авторизация в TikTok\n\n"
            "Нажмите кнопку ниже, чтобы предоставить боту доступ к вашему аккаунту.\n\n"
            "⚠️ После авторизации вы будете перенаправлены на Redirect URI. "
            "Вам нужно будет скопировать код из URL (параметр 'code') "
            "и отправить его боту командой /callback <code>"
        ),
        reply_markup=keyboard
    )


@router.message(Command("callback"))
async def cmd_callback(message: Message):
    """
    Обработчик команды /callback - получение authorization code.
    Использование: /callback <authorization_code>
    """
    tg_user_id = message.from_user.id
    args = message.text.split(maxsplit=1)
    
    if len(args) < 2:
        await message.answer("❌ Использование: /callback <authorization_code>")
        return
    
    code = args[1]
    
    # Получаем code_verifier из хранилища
    stored_data = await bot.storage.get_data(chat_id=tg_user_id, user_id=tg_user_id)
    code_verifier = stored_data.get('code_verifier')
    
    if not code_verifier:
        await message.answer(
            "❌ Сначала выполните команду /auth для получения ссылки на авторизацию."
        )
        return
    
    try:
        # Обмениваем code на токен
        token_data = await tiktok_client.exchange_code_for_token(code, code_verifier)
        
        # Сохраняем токены в БД
        await db.save_user_tokens(
            tg_user_id=tg_user_id,
            tiktok_open_id=token_data['open_id'],
            access_token=token_data['access_token'],
            refresh_token=token_data['refresh_token'],
            expires_in=token_data['expires_in'],
            scope=token_data.get('scope', '')
        )
        
        # Очищаем временные данные
        await bot.storage.set_data(chat_id=tg_user_id, user_id=tg_user_id, data={})
        
        await message.answer(
            "✅ Успешная авторизация!\n\n"
            "Теперь вы можете отправлять видео для публикации в TikTok."
        )
        
    except TikTokAPIError as e:
        logger.error(f"Ошибка авторизации: {e}")
        await message.answer(f"❌ Ошибка авторизации: {e.message}")


@router.message(Command("help"))
async def cmd_help(message: Message):
    """Обработчик команды /help."""
    text = (
        "📖 Помощь по боту\n\n"
        "🎥 Загрузка видео:\n"
        "1. Отправьте видеофайл (mp4/mov, до 500MB, до 10 минут)\n"
        "2. Бот спросит описание - отправьте текст\n"
        "3. Дождитесь подтверждения публикации\n\n"
        "📊 Управление видео:\n"
        "/videos - Список ваших загруженных видео\n"
        "/stats <video_id> - Статистика по видео\n"
        "/comments <video_id> - Комментарии к видео\n\n"
        "💬 Работа с комментариями:\n"
        "- Нажмите на комментарий в списке\n"
        "- Отправьте текст ответа\n\n"
        "🔐 Авторизация:\n"
        "/auth - Подключить TikTok аккаунт\n"
        "/logout - Отключить аккаунт\n\n"
        "⚙️ Команды:\n"
        "/start - Главное меню\n"
        "/cancel - Отменить текущее действие"
    )
    
    await message.answer(text)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    """Отмена текущего действия."""
    await state.clear()
    await message.answer("✅ Действие отменено.")


@router.message(Command("logout"))
async def cmd_logout(message: Message):
    """Отключение аккаунта TikTok."""
    tg_user_id = message.from_user.id
    
    await db.delete_user(tg_user_id)
    
    await message.answer(
        "✅ Аккаунт TikTok отключен.\n\n"
        "Используйте /auth для повторной авторизации."
    )


@router.message(Command("videos"))
async def cmd_videos(message: Message):
    """Список загруженных видео пользователя."""
    tg_user_id = message.from_user.id
    
    videos = await db.get_user_videos(tg_user_id, limit=10)
    
    if not videos:
        await message.answer("📭 У вас пока нет загруженных видео.")
        return
    
    text = "📹 Ваши последние видео:\n\n"
    
    for video in videos:
        status_emoji = {
            'uploading': '⏳',
            'published': '✅',
            'processing': '🔄',
            'failed': '❌',
        }.get(video['status'], '❓')
        
        text += (
            f"{status_emoji} <b>Video ID:</b> <code>{video['tiktok_video_id']}</code>\n"
            f"   Статус: {video['status']}\n"
            f"   Дата: {datetime.fromtimestamp(video['created_at']).strftime('%d.%m.%Y %H:%M')}\n\n"
        )
    
    await message.answer(text, parse_mode="HTML")


@router.message(Command("stats"))
async def cmd_stats(message: Message):
    """Статистика по видео."""
    tg_user_id = message.from_user.id
    args = message.text.split(maxsplit=1)
    
    if len(args) < 2:
        await message.answer("❌ Использование: /stats <video_id>")
        return
    
    video_id = args[1]
    
    try:
        access_token = await tiktok_client.get_valid_token(tg_user_id)
        metrics = await tiktok_client.get_video_analytics(access_token, video_id)
        
        text = (
            f"📊 Статистика для видео <code>{video_id}</code>:\n\n"
            f"👁️ Просмотры: {metrics['views']:,}\n"
            f"❤️ Лайки: {metrics['likes']:,}\n"
            f"💬 Комментарии: {metrics['comments']:,}\n"
            f"↪️ Репосты: {metrics['shares']:,}\n"
            f"👤 Посещения профиля: {metrics['profile_visits']:,}"
        )
        
        await message.answer(text, parse_mode="HTML")
        
    except TikTokAPIError as e:
        await message.answer(f"❌ Ошибка получения статистики: {e.message}")


@router.message(Command("comments"))
async def cmd_comments(message: Message):
    """Получение комментариев к видео."""
    tg_user_id = message.from_user.id
    args = message.text.split(maxsplit=1)
    
    if len(args) < 2:
        await message.answer("❌ Использование: /comments <video_id>")
        return
    
    video_id = args[1]
    
    try:
        access_token = await tiktok_client.get_valid_token(tg_user_id)
        comments_data = await tiktok_client.get_comments(access_token, video_id, limit=10)
        
        if not comments_data['comments']:
            await message.answer(f"💬 К видео {video_id} пока нет комментариев.")
            return
        
        text = f"💬 Комментарии к видео <code>{video_id}</code>:\n\n"
        
        for i, comment in enumerate(comments_data['comments'], 1):
            text += (
                f"{i}. <b>{comment['user']['display_name']}</b>\n"
                f"   {comment['text']}\n"
                f"   👍 {comment['like_count']} | 💬 {comment['reply_count']}\n\n"
            )
        
        # Добавляем клавиатуру для ответов
        keyboard = get_comments_keyboard(video_id, comments_data['comments'])
        
        await message.answer(text, parse_mode="HTML", reply_markup=keyboard)
        
    except TikTokAPIError as e:
        await message.answer(f"❌ Ошибка получения комментариев: {e.message}")


# ========== ЗАГРУЗКА ВИДЕО ==========

@router.message(F.video)
async def handle_video(message: Message, state: FSMContext):
    """Обработка полученного видео."""
    tg_user_id = message.from_user.id
    
    # Проверка авторизации
    if not await check_user_authorized(tg_user_id):
        await message.answer(
            "❌ Сначала авторизуйтесь в TikTok командой /auth"
        )
        return
    
    video = message.video
    
    # Проверка размера
    if video.file_size > config.MAX_VIDEO_SIZE:
        await message.answer(
            f"❌ Видео слишком большое ({video.file_size / 1024 / 1024:.1f}MB). "
            f"Максимальный размер: {config.MAX_VIDEO_SIZE / 1024 / 1024:.1f}MB"
        )
        return
    
    # Скачиваем видео
    processing_msg = await message.answer("⏳ Скачиваю видео...")
    
    try:
        file = await bot.get_file(video.file_id)
        
        with tempfile.NamedTemporaryFile(delete=False, suffix='.mp4') as tmp_file:
            await bot.download_file(file.file_path, tmp_file.name)
            temp_path = Path(tmp_file.name)
        
        # Валидация видео
        await processing_msg.edit_text("🔍 Проверяю видео...")
        
        try:
            video_info = await validate_video(temp_path)
        except VideoValidationError as e:
            await processing_msg.edit_text(f"❌ Ошибка валидации: {e}")
            temp_path.unlink()
            return
        
        # Сохраняем информацию о видео в состоянии
        await state.update_data({
            'temp_path': str(temp_path),
            'file_size': video.file_size,
            'video_info': video_info,
        })
        
        await processing_msg.edit_text(
            f"✅ Видео принято!\n\n"
            f"📊 Информация:\n"
            f"• Длительность: {video_info['duration']:.1f}с\n"
            f"• Размер: {video_info['size'] / 1024 / 1024:.1f}MB\n"
            f"• Разрешение: {video_info['width']}x{video_info['height']}\n"
            f"• Кодек: {video_info['video_codec']}\n\n"
            "📝 Отправьте описание для видео (до 150 символов):\n"
            "(или отправьте '-' чтобы пропустить)"
        )
        
        await state.set_state(UploadVideoState.waiting_for_description)
        
    except Exception as e:
        logger.error(f"Ошибка обработки видео: {e}")
        await processing_msg.edit_text(f"❌ Ошибка: {e}")
        if 'temp_path' in locals():
            temp_path.unlink()


@router.message(UploadVideoState.waiting_for_description)
async def handle_description(message: Message, state: FSMContext):
    """Обработка описания к видео."""
    tg_user_id = message.from_user.id
    description = message.text.strip()
    
    if description == '-':
        description = ""
    
    # Получаем данные из состояния
    data = await state.get_data()
    temp_path = Path(data['temp_path'])
    
    if not temp_path.exists():
        await message.answer("❌ Ошибка: файл видео не найден.")
        await state.clear()
        return
    
    await state.set_state(UploadVideoState.uploading)
    
    progress_msg = await message.answer("🚀 Начинаю загрузку в TikTok...")
    
    try:
        # Читаем файл
        video_bytes = temp_path.read_bytes()
        
        # Загружаем и публикуем
        await progress_msg.edit_text("📤 Загрузка видео...")
        
        result = await tiktok_client.upload_and_publish(
            tg_user_id=tg_user_id,
            video_bytes=video_bytes,
            description=description,
        )
        
        # Сохраняем в БД
        await db.save_video(
            tg_user_id=tg_user_id,
            tiktok_video_id=result['video_id'],
            description=description,
        )
        
        # Обновляем статус после публикации
        if result['status'] == 'published':
            await db.update_video_status(
                tiktok_video_id=result['video_id'],
                status='published',
                publish_id=result['publish_id']
            )
        
        # Удаляем временный файл
        temp_path.unlink()
        
        # Формируем ответ
        if result['status'] == 'published':
            text = (
                "✅ Видео успешно опубликовано!\n\n"
                f"🎬 Video ID: <code>{result['video_id']}</code>\n"
                f"🔗 Ссылка: {result.get('share_url', 'Недоступна')}\n\n"
                "Используйте команды:\n"
                f"/stats {result['video_id']} - Статистика\n"
                f"/comments {result['video_id']} - Комментарии"
            )
            
            # Добавляем кнопки действий
            keyboard = get_video_actions_keyboard(result['video_id'])
            await progress_msg.edit_text(text, parse_mode="HTML", reply_markup=keyboard)
            
        elif result['status'] == 'processing':
            text = (
                "⏳ Видео загружено и обрабатывается...\n\n"
                f"🎬 Video ID: <code>{result['video_id']}</code>\n\n"
                "TikTok может обрабатывать видео несколько минут. "
                "Проверьте статус позже командой /videos"
            )
            await progress_msg.edit_text(text, parse_mode="HTML")
            
        else:
            await progress_msg.edit_text(f"⚠️ Статус: {result['status']}\n{result.get('message', '')}")
        
        await state.clear()
        
    except TikTokAPIError as e:
        logger.error(f"Ошибка загрузки: {e}")
        temp_path.unlink()
        await progress_msg.edit_text(f"❌ Ошибка загрузки: {e.message}")
        await state.clear()
        
    except Exception as e:
        logger.error(f"Неожиданная ошибка: {e}")
        temp_path.unlink()
        await progress_msg.edit_text(f"❌ Неожиданная ошибка: {e}")
        await state.clear()


# ========== CALLBACK QUERY HANDLERS ==========

@router.callback_query(F.data.startswith("stats:"))
async def callback_stats(callback: CallbackQuery):
    """Обработка запроса статистики из inline-кнопки."""
    video_id = callback.data.split(":")[1]
    tg_user_id = callback.from_user.id
    
    await callback.answer("📊 Загружаю статистику...")
    
    try:
        access_token = await tiktok_client.get_valid_token(tg_user_id)
        metrics = await tiktok_client.get_video_analytics(access_token, video_id)
        
        text = (
            f"📊 Статистика для видео <code>{video_id}</code>:\n\n"
            f"👁️ Просмотры: {metrics['views']:,}\n"
            f"❤️ Лайки: {metrics['likes']:,}\n"
            f"💬 Комментарии: {metrics['comments']:,}\n"
            f"↪️ Репосты: {metrics['shares']:,}\n"
            f"👤 Посещения профиля: {metrics['profile_visits']:,}"
        )
        
        await callback.message.answer(text, parse_mode="HTML")
        
    except TikTokAPIError as e:
        await callback.message.answer(f"❌ Ошибка: {e.message}")


@router.callback_query(F.data.startswith("comments:"))
async def callback_comments(callback: CallbackQuery):
    """Обработка запроса комментариев из inline-кнопки."""
    video_id = callback.data.split(":")[1]
    tg_user_id = callback.from_user.id
    
    await callback.answer("💬 Загружаю комментарии...")
    
    try:
        access_token = await tiktok_client.get_valid_token(tg_user_id)
        comments_data = await tiktok_client.get_comments(access_token, video_id, limit=10)
        
        if not comments_data['comments']:
            await callback.message.answer(f"💬 К видео пока нет комментариев.")
            return
        
        text = f"💬 Комментарии к видео <code>{video_id}</code>:\n\n"
        
        for i, comment in enumerate(comments_data['comments'], 1):
            text += (
                f"{i}. <b>{comment['user']['display_name']}</b>\n"
                f"   {comment['text']}\n"
                f"   👍 {comment['like_count']}\n\n"
            )
        
        # Клавиатура для ответов
        buttons = []
        for comment in comments_data['comments'][:5]:
            buttons.append([InlineKeyboardButton(
                text=f"💬 Ответить: {comment['user']['display_name']}",
                callback_data=f"reply_comment:{video_id}:{comment['id']}"
            )])
        
        buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"back:{video_id}")])
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        
        await callback.message.answer(text, parse_mode="HTML", reply_markup=keyboard)
        
    except TikTokAPIError as e:
        await callback.message.answer(f"❌ Ошибка: {e.message}")


@router.callback_query(F.data.startswith("reply_comment:"))
async def callback_reply_comment(callback: CallbackQuery, state: FSMContext):
    """Начало ответа на комментарий."""
    parts = callback.data.split(":")
    video_id = parts[1]
    comment_id = parts[2]
    tg_user_id = callback.from_user.id
    
    await callback.answer()
    
    # Сохраняем состояние для ответа
    await db.save_comment_state(
        tg_user_id=tg_user_id,
        tiktok_video_id=video_id,
        parent_comment_id=comment_id,
        parent_comment_text="",
        commentor_name=""
    )
    
    await state.set_state(ReplyCommentState.waiting_for_reply)
    await state.update_data({'video_id': video_id, 'comment_id': comment_id})
    
    await callback.message.answer(
        f"✍️ Отправьте текст ответа на комментарий.\n\n"
        f"Чтобы отменить, отправьте /cancel"
    )


@router.message(ReplyCommentState.waiting_for_reply)
async def handle_reply_text(message: Message, state: FSMContext):
    """Отправка ответа на комментарий."""
    tg_user_id = message.from_user.id
    reply_text = message.text.strip()
    
    data = await state.get_data()
    video_id = data['video_id']
    comment_id = data['comment_id']
    
    try:
        access_token = await tiktok_client.get_valid_token(tg_user_id)
        
        result = await tiktok_client.reply_to_comment(
            access_token=access_token,
            video_id=video_id,
            parent_comment_id=comment_id,
            reply_text=reply_text
        )
        
        await message.answer(
            f"✅ Ответ отправлен!\n\n"
            f"Comment ID: <code>{result['id']}</code>"
        , parse_mode="HTML")
        
        await state.clear()
        await db.clear_comment_state(tg_user_id)
        
    except TikTokAPIError as e:
        await message.answer(f"❌ Ошибка отправки ответа: {e.message}")


@router.callback_query(F.data.startswith("back:"))
@router.callback_query(F.data.startswith("back_to_video:"))
async def callback_back(callback: CallbackQuery, state: FSMContext):
    """Возврат к предыдущему экрану."""
    await callback.answer()
    await state.clear()
    
    video_id = callback.data.split(":")[1]
    
    await callback.message.answer(
        f"🎬 Видео: <code>{video_id}</code>\n\n"
        "Выберите действие:",
        parse_mode="HTML",
        reply_markup=get_video_actions_keyboard(video_id)
    )


# ========== ЗАПУСК ==========

async def main():
    """Точка входа для запуска бота."""
    logger.info("Запуск бота...")
    
    try:
        # Удаление webhook для использования polling
        await bot.delete_webhook(drop_pending_updates=True)
        
        # Запуск polling
        await dp.start_polling(bot)
        
    finally:
        # Graceful shutdown
        await tiktok_client.close()
        await bot.session.close()
        logger.info("Бот остановлен")


if __name__ == "__main__":
    asyncio.run(main())
