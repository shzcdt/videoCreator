# TikTok Telegram Bot - Инструкция по установке и настройке

## 📋 Описание

Telegram-бот для публикации видео в TikTok через официальное TikTok Open API v2.

**Возможности:**
- ✅ Загрузка видео (mp4/mov, до 500MB, до 10 минут)
- ✅ Публикация с описанием и настройками приватности
- ✅ Получение статистики (просмотры, лайки, комментарии, репосты)
- ✅ Просмотр и ответы на комментарии
- ✅ OAuth 2.0 + PKCE аутентификация
- ✅ Автоматическое обновление токенов

---

## 🔧 Требования

### Системные требования
- Python 3.10+
- ffmpeg/ffprobe (для валидации видео)
- SQLite3 (входит в Python)

### Установка зависимостей

```bash
# Установка пакетов Python
pip install -r requirements.txt

# Установка ffmpeg (обязательно для валидации видео)
# Ubuntu/Debian:
sudo apt update && sudo apt install ffmpeg

# macOS:
brew install ffmpeg

# Windows: скачайте с https://ffmpeg.org/download.html
```

---

## 🎯 Настройка TikTok Developer Portal

### Шаг 1: Регистрация приложения

1. Перейдите на [TikTok Developer Portal](https://developers.tiktok.com/)
2. Войдите через свой TikTok аккаунт
3. Создайте новое приложение:
   - Нажмите "Create App"
   - Выберите тип приложения: "Web App"
   - Заполните информацию о приложении

### Шаг 2: Настройка OAuth

1. В настройках приложения перейдите в раздел "OAuth"
2. Добавьте **Redirect URI**:
   ```
   https://yourdomain.com/tiktok/callback
   ```
   ⚠️ **Важно:** Для локальной разработки можно использовать туннель (ngrok):
   ```bash
   ngrok http 8000
   # Используйте URL вида: https://xxxx-xxxx.ngrok.io/tiktok/callback
   ```

3. Скопируйте **Client Key** и **Client Secret**

### Шаг 3: Настройка scopes (разрешений)

Запросите следующие разрешения в настройках приложения:
- `video.upload` - загрузка видео
- `video.publish` - публикация видео
- `video.analytics` - получение статистики
- `comment.list` - чтение комментариев
- `comment.publish` - публикация ответов на комментарии

⚠️ **Важно:** После отправки приложения на модерацию TikTok проверит ваше приложение. 
Это может занять от нескольких дней до недель. До одобрения доступны только тестовые аккаунты.

### Шаг 4: Добавление тестовых пользователей

До прохождения модерации:
1. В разделе "Users" добавьте свои TikTok аккаунты как тестовых пользователей
2. Только эти аккаунты смогут авторизоваться в боте

---

## ⚙️ Настройка бота

### Шаг 1: Создание Telegram бота

1. Откройте [@BotFather](https://t.me/BotFather) в Telegram
2. Отправьте команду `/newbot`
3. Следуйте инструкциям, получите токен бота

### Шаг 2: Создание .env файла

```bash
cp .env.example .env
```

Заполните `.env`:

```ini
# ========== TELEGRAM BOT ==========
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrsTUVwxyz

# ========== TIKTOK API CREDENTIALS ==========
TIKTOK_CLIENT_ID=your_client_key_from_tiktok
TIKTOK_CLIENT_SECRET=your_client_secret_from_tiktok
TIKTOK_REDIRECT_URI=https://yourdomain.com/tiktok/callback

# ========== SCOPES ==========
TIKTOK_SCOPES=video.upload video.publish video.analytics comment.list comment.publish

# ========== DATABASE ==========
DATABASE_PATH=./tiktok_bot.db

# ========== LOGGING ==========
LOG_LEVEL=INFO
LOG_FILE=./bot.log

# ========== VIDEO LIMITS ==========
MAX_VIDEO_SIZE=524288000
MAX_VIDEO_DURATION=600

# ========== API SETTINGS ==========
API_TIMEOUT=30
MAX_RETRIES=5
RETRY_BASE_DELAY=2
```

---

## 🚀 Запуск бота

### Обычный запуск

```bash
python main.py
```

### Запуск в фоновом режиме (Linux/macOS)

```bash
nohup python main.py > bot.log 2>&1 &
```

### Запуск через systemd (production)

Создайте файл `/etc/systemd/system/tiktok-bot.service`:

```ini
[Unit]
Description=TikTok Telegram Bot
After=network.target

[Service]
Type=simple
User=www-data
WorkingDirectory=/path/to/bot
Environment=PATH=/usr/bin:/usr/local/bin
ExecStart=/usr/bin/python3 /path/to/bot/main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Активация:

```bash
sudo systemctl daemon-reload
sudo systemctl enable tiktok-bot
sudo systemctl start tiktok-bot
sudo systemctl status tiktok-bot
```

---

## 📱 Использование бота

### Команды

| Команда | Описание |
|---------|----------|
| `/start` | Главное меню |
| `/auth` | Авторизация в TikTok |
| `/callback <code>` | Ввод authorization code |
| `/videos` | Список загруженных видео |
| `/stats <video_id>` | Статистика видео |
| `/comments <video_id>` | Комментарии к видео |
| `/logout` | Отключить аккаунт |
| `/cancel` | Отменить действие |
| `/help` | Помощь |

### Процесс загрузки видео

1. Отправьте видеофайл боту (как документ или видео)
2. Бот проверит формат и размер
3. Отправьте описание (до 150 символов) или `-` для пропуска
4. Дождитесь подтверждения публикации

### Процесс авторизации

1. Отправьте `/auth`
2. Нажмите кнопку "Авторизоваться в TikTok"
3. Разрешите доступ к аккаунту
4. Скопируйте `code` из URL redirect URI
5. Отправьте боту: `/callback <code>`

---

## 🔍 Структура проекта

```
/workspace
├── config.py        # Конфигурация и переменные окружения
├── tiktok_api.py    # Клиент TikTok API (OAuth, upload, analytics, comments)
├── bot.py           # Aiogram хендлеры и FSM логика
├── storage.py       # SQLite база данных
├── utils.py         # Утилиты (логирование, retry, валидация)
├── main.py          # Точка входа
├── requirements.txt # Зависимости Python
├── .env.example     # Шаблон переменных окружения
└── README.md        # Эта инструкция
```

---

## ⚠️ Важные ограничения и предупреждения

### Ограничения TikTok API

1. **Модерация приложения**
   - Приложение должно пройти модерацию TikTok
   - До одобрения работают только тестовые аккаунты
   - Процесс модерации: 3-14 дней

2. **Лимиты публикации**
   - Максимум 20 видео в день на аккаунт
   - Максимальный размер: 500MB
   - Максимальная длительность: 10 минут
   - Рекомендуемое разрешение: 1080x1920 (9:16)

3. **Требования к видео**
   - Формат: MP4 или MOV
   - Видеокодек: H.264
   - Аудиокодек: AAC
   - FPS: 23-60

4. **Задержки метрик**
   - Статистика появляется с задержкой 5-30 минут
   - Первые метрики могут быть неполными
   - Кэш статистики обновляется каждые 5 минут

5. **Rate Limiting**
   - API имеет скрытые лимиты запросов
   - При получении 429 ошибка - автоматический retry
   - Рекомендуется не более 100 запросов в минуту

### Безопасность

1. **Хранение токенов**
   - Токены хранятся в SQLite базе
   - Access token автоматически обновляется
   - Refresh token хранится в зашифрованном виде (рекомендуется добавить шифрование)

2. **Логи**
   - Чувствительные данные маскируются в логах
   - Не логируйте полные токены в production

3. **HTTPS обязателен**
   - Redirect URI должен использовать HTTPS
   - Для локальной разработки используйте ngrok/tunnel

---

## 🐛 Отладка и логи

### Просмотр логов

```bash
tail -f bot.log
```

### Режим отладки

В `.env` установите:
```ini
LOG_LEVEL=DEBUG
```

### Общие проблемы

| Проблема | Решение |
|----------|---------|
| "Пользователь не авторизован" | Выполните `/auth` и `/callback` |
| "Ошибка валидации видео" | Проверьте кодек через ffprobe, конвертируйте в H.264/AAC |
| "Таймаут при загрузке" | Увеличьте `API_TIMEOUT` в `.env` |
| "429 Too Many Requests" | Подождите, API ограничивает частоту запросов |
| "Invalid redirect_uri" | Проверьте точное совпадение в TikTok Developer Portal |

---

## 📚 Ссылки

- [TikTok Open API Documentation](https://developers.tiktok.com/doc/login-kit-web/)
- [TikTok API Reference](https://developers.tiktok.com/doc/open-api-overview/)
- [Aiogram Documentation](https://docs.aiogram.dev/)
- [OAuth 2.0 PKCE RFC](https://datatracker.ietf.org/doc/html/rfc7636)

---

## 📄 Лицензия

MIT License
