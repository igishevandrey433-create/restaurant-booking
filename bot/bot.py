"""
Telegram-бот с AI для бронирования столиков.
YandexGPT извлекает параметры из свободного текста.
Движок правил (FastAPI) принимает решения о доступности.
"""
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Optional

import httpx
from telegram import (
    InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, Update
)
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler,
    ContextTypes, MessageHandler, filters
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

# ─── Конфиг ──────────────────────────────────────────────────────────────────

API_URL          = os.getenv("API_URL", "http://localhost:8000")
BOT_TOKEN        = os.getenv("TELEGRAM_BOT_TOKEN", "")
YC_API_KEY       = os.getenv("YC_API_KEY", "")
YC_FOLDER_ID     = os.getenv("YC_FOLDER_ID", "")
YANDEX_GPT_URL   = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"

# ─── YandexGPT — извлечение параметров брони ─────────────────────────────────

EXTRACT_PROMPT = """Ты — ассистент бронирования ресторана. Извлеки параметры брони из сообщения гостя.

Верни ТОЛЬКО валидный JSON без пояснений:
{
  "guest_name": "имя или null",
  "guest_phone": "телефон в формате +7... или null",
  "guests_count": число или null,
  "date": "YYYY-MM-DD или null",
  "time": "HH:MM или null",
  "occasion": "день рождения / корпоратив / другое или null",
  "zone": "зал / веранда / null",
  "wishes": "пожелания или null",
  "intent": "new_booking / cancel / move / info / waiting_list / operator"
}

Сегодня: {today}
Если гость пишет "завтра" — это {tomorrow}.
Если не указал время — null.
Если не указал имя — null.
intent = new_booking если хочет забронировать.
intent = cancel если хочет отменить.
intent = move если хочет перенести.
intent = operator если просит человека/оператора.
intent = info если просто спрашивает."""


async def extract_booking_params(text: str) -> dict:
    """Вызывает YandexGPT для извлечения параметров из текста гостя."""
    today    = datetime.now().strftime("%Y-%m-%d")
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    payload = {
        "modelUri": f"gpt://{YC_FOLDER_ID}/yandexgpt-lite",
        "completionOptions": {"stream": False, "temperature": 0.1, "maxTokens": 500},
        "messages": [
            {"role": "system", "text": EXTRACT_PROMPT.format(today=today, tomorrow=tomorrow)},
            {"role": "user",   "text": text},
        ],
    }
    headers = {"Authorization": f"Api-Key {YC_API_KEY}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(YANDEX_GPT_URL, json=payload, headers=headers)
            resp.raise_for_status()
            raw = resp.json()["result"]["alternatives"][0]["message"]["text"]
            # Убираем markdown-обёртки если есть
            raw = re.sub(r"```json|```", "", raw).strip()
            return json.loads(raw)
    except Exception as e:
        log.error(f"YandexGPT error: {e}")
        return {"intent": "new_booking"}


# ─── API клиент ───────────────────────────────────────────────────────────────

async def api_get_venues() -> list:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(f"{API_URL}/venues/")
        return r.json() if r.status_code == 200 else []


async def api_check_availability(venue_id: str, params: dict) -> dict:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(f"{API_URL}/bookings/check-availability", json={
            "venue_id":     venue_id,
            "guests_count": params.get("guests_count", 2),
            "start_at":     params["start_at"],
            "duration_hours": params.get("duration_hours", 2.0),
        })
        return r.json() if r.status_code == 200 else {"available": False}


async def api_create_booking(venue_id: str, table_id: str, params: dict) -> dict:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(f"{API_URL}/bookings/", json={
            "venue_id":     venue_id,
            "table_id":     table_id,
            "guest_name":   params.get("guest_name", "Гость"),
            "guest_phone":  params.get("guest_phone"),
            "guests_count": params.get("guests_count", 2),
            "start_at":     params["start_at"],
            "duration_hours": params.get("duration_hours", 2.0),
            "occasion":     params.get("occasion"),
            "wishes":       params.get("wishes"),
            "source":       "telegram",
        })
        return r.json() if r.status_code == 200 else None


# ─── Состояние диалога ────────────────────────────────────────────────────────

# Простое in-memory хранилище (для продакшна — Redis)
user_sessions: dict[int, dict] = {}

def get_session(user_id: int) -> dict:
    if user_id not in user_sessions:
        user_sessions[user_id] = {"step": "idle", "params": {}, "venue_id": None}
    return user_sessions[user_id]

def clear_session(user_id: int):
    user_sessions[user_id] = {"step": "idle", "params": {}, "venue_id": None}


# ─── Хелперы ─────────────────────────────────────────────────────────────────

def build_start_at(date_str: str, time_str: str) -> Optional[str]:
    """Собирает ISO datetime из даты и времени."""
    try:
        dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
        return dt.isoformat()
    except Exception:
        return None


def format_booking_summary(params: dict, venue_name: str) -> str:
    dt = datetime.fromisoformat(params["start_at"])
    date_fmt = dt.strftime("%d.%m.%Y в %H:%M")
    name    = params.get("guest_name", "—")
    guests  = params.get("guests_count", 2)
    zone    = params.get("zone") or "без разницы"
    occasion = f"\nПовод: {params['occasion']}" if params.get("occasion") else ""
    wishes   = f"\nПожелания: {params['wishes']}" if params.get("wishes") else ""

    return (
        f"Ресторан: {venue_name}\n"
        f"Дата: {date_fmt}\n"
        f"Гостей: {guests}\n"
        f"Имя: {name}\n"
        f"Зона: {zone}"
        f"{occasion}{wishes}"
    )


# ─── Handlers ─────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    clear_session(update.effective_user.id)
    venues = await api_get_venues()

    if not venues:
        await update.message.reply_text(
            "Привет! К сожалению, пока нет доступных заведений. Попробуйте позже."
        )
        return

    if len(venues) == 1:
        # Одно заведение — сразу к нему
        session = get_session(update.effective_user.id)
        session["venue_id"]   = venues[0]["id"]
        session["venue_name"] = venues[0]["name"]
        session["step"]       = "collecting"
        await update.message.reply_text(
            f"Привет! Я помогу забронировать столик в {venues[0]['name']} 🍽\n\n"
            "Напишите когда хотите прийти, сколько вас будет и любые пожелания.\n\n"
            "Например: _Хочу столик на двоих в пятницу в 19:00, лучше на веранде_",
            parse_mode="Markdown"
        )
        return

    # Несколько заведений — предлагаем выбор
    keyboard = [[InlineKeyboardButton(v["name"], callback_data=f"venue_{v['id']}_{v['name']}")] for v in venues]
    await update.message.reply_text(
        "Привет! Выберите заведение:",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def cb_venue_select(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    _, venue_id, venue_name = query.data.split("_", 2)

    session = get_session(query.from_user.id)
    session["venue_id"]   = venue_id
    session["venue_name"] = venue_name
    session["step"]       = "collecting"

    await query.edit_message_text(
        f"Отлично, {venue_name}!\n\n"
        "Напишите когда хотите прийти и сколько вас будет.\n"
        "Например: _Столик на троих в субботу в 20:00_",
        parse_mode="Markdown"
    )


async def handle_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text    = update.message.text
    session = get_session(user_id)

    if session["step"] == "idle":
        await cmd_start(update, ctx)
        return

    # Шаг — ввод имени
    if session["step"] == "ask_name":
        session["params"]["guest_name"] = text.strip()
        session["step"] = "confirm"
        await send_confirm(update, session)
        return

    # Шаг — ввод телефона
    if session["step"] == "ask_phone":
        session["params"]["guest_phone"] = text.strip()
        # Если имени нет — спрашиваем
        if not session["params"].get("guest_name"):
            session["step"] = "ask_name"
            await update.message.reply_text("Как вас зовут?")
        else:
            session["step"] = "confirm"
            await send_confirm(update, session)
        return

    # Основной шаг — сбор параметров через AI
    if session["step"] == "collecting":
        await update.message.reply_text("Секунду, проверяю наличие столиков...")

        extracted = await extract_booking_params(text)
        intent    = extracted.get("intent", "new_booking")

        if intent == "operator":
            await update.message.reply_text(
                "Хорошо, передаю вас администратору. Он свяжется с вами в ближайшее время."
            )
            clear_session(user_id)
            return

        if intent == "cancel":
            await update.message.reply_text(
                "Чтобы отменить бронь, напишите номер телефона, на который она оформлена."
            )
            return

        if intent not in ("new_booking", "waiting_list"):
            await update.message.reply_text(
                "Я помогаю с бронированием столиков. Напишите когда хотите прийти и сколько вас будет."
            )
            return

        # Обновляем параметры
        params = session["params"]
        for key in ("guest_name", "guest_phone", "guests_count", "date", "time", "occasion", "zone", "wishes"):
            if extracted.get(key):
                params[key] = extracted[key]

        # Проверяем что есть дата и время
        if not params.get("date"):
            session["step"] = "collecting"
            await update.message.reply_text("На какую дату хотите забронировать?")
            return

        if not params.get("time"):
            session["step"] = "collecting"
            await update.message.reply_text("На какое время?")
            return

        start_at = build_start_at(params["date"], params["time"])
        if not start_at:
            await update.message.reply_text("Не смог разобрать дату. Напишите, например: 20 июня в 19:00")
            return

        params["start_at"] = start_at

        # Проверяем доступность
        result = await api_check_availability(session["venue_id"], params)

        if result.get("available") and result.get("tables"):
            # Есть стол — сохраняем и спрашиваем имя если нет
            session["params"]["table_id"] = result["tables"][0]["id"]
            session["step"] = "ask_phone" if not params.get("guest_phone") else "confirm"

            if session["step"] == "ask_phone":
                await update.message.reply_text("Отлично, столик есть! Ваш номер телефона для подтверждения?")
            else:
                await send_confirm(update, session)

        elif result.get("alternatives"):
            # Предлагаем альтернативы
            alts = result["alternatives"]
            keyboard = []
            for a in alts:
                dt  = datetime.fromisoformat(a["start_at"])
                lbl = dt.strftime("%d.%m в %H:%M")
                keyboard.append([InlineKeyboardButton(lbl, callback_data=f"alt_{a['start_at']}_{a['end_at']}_{a['table']['id']}")])
            keyboard.append([InlineKeyboardButton("Лист ожидания", callback_data="waiting")])
            keyboard.append([InlineKeyboardButton("Другое время", callback_data="other_time")])

            dt_req = datetime.fromisoformat(start_at).strftime("%d.%m в %H:%M")
            await update.message.reply_text(
                f"На {dt_req} свободных столиков нет.\n\nМогу предложить:",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )

        else:
            # Совсем ничего нет
            keyboard = [
                [InlineKeyboardButton("Лист ожидания", callback_data="waiting")],
                [InlineKeyboardButton("Позвонить администратору", callback_data="operator")],
            ]
            await update.message.reply_text(
                "К сожалению, на эту дату свободных столиков нет.\n"
                "Могу добавить вас в лист ожидания — напишем как только появится место.",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )


async def cb_alternative(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    session = get_session(user_id)

    if query.data == "waiting":
        await query.edit_message_text(
            "Добавил вас в лист ожидания. Напишем как только появится столик!"
        )
        clear_session(user_id)
        return

    if query.data == "operator":
        await query.edit_message_text(
            "Передаю запрос администратору. Он свяжется с вами в ближайшее время."
        )
        clear_session(user_id)
        return

    if query.data == "other_time":
        session["step"] = "collecting"
        await query.edit_message_text("Напишите удобное время:")
        return

    if query.data.startswith("alt_"):
        _, start_at, end_at, table_id = query.data.split("_", 3)
        session["params"]["start_at"] = start_at
        session["params"]["table_id"] = table_id

        if not session["params"].get("guest_phone"):
            session["step"] = "ask_phone"
            dt = datetime.fromisoformat(start_at).strftime("%d.%m в %H:%M")
            await query.edit_message_text(f"Отлично, бронирую на {dt}! Ваш номер телефона?")
        else:
            session["step"] = "confirm"
            await query.edit_message_text("Подтверждаете бронирование?")
            await send_confirm_query(query, session)


async def cb_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    session = get_session(user_id)

    if query.data == "confirm_yes":
        result = await api_create_booking(
            session["venue_id"],
            session["params"]["table_id"],
            session["params"],
        )
        if result and result.get("id"):
            dt = datetime.fromisoformat(session["params"]["start_at"]).strftime("%d.%m.%Y в %H:%M")
            await query.edit_message_text(
                f"Бронь подтверждена!\n\n"
                f"📅 {dt}\n"
                f"👥 Гостей: {session['params'].get('guests_count', 2)}\n"
                f"📍 {session.get('venue_name', '')}\n\n"
                f"За 2 часа пришлю напоминание. Ждём вас!"
            )
        else:
            await query.edit_message_text(
                "Что-то пошло не так при создании брони. Попробуйте ещё раз или позвоните нам."
            )
        clear_session(user_id)

    elif query.data == "confirm_no":
        session["step"] = "collecting"
        await query.edit_message_text("Хорошо, давайте попробуем снова. Напишите удобное время:")


async def send_confirm(update: Update, session: dict):
    summary  = format_booking_summary(session["params"], session.get("venue_name", ""))
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Подтвердить", callback_data="confirm_yes"),
        InlineKeyboardButton("Изменить",    callback_data="confirm_no"),
    ]])
    await update.message.reply_text(
        f"Проверьте бронь:\n\n{summary}",
        reply_markup=keyboard
    )


async def send_confirm_query(query, session: dict):
    summary  = format_booking_summary(session["params"], session.get("venue_name", ""))
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Подтвердить", callback_data="confirm_yes"),
        InlineKeyboardButton("Изменить",    callback_data="confirm_no"),
    ]])
    await query.message.reply_text(
        f"Проверьте бронь:\n\n{summary}",
        reply_markup=keyboard
    )


# ─── Запуск ───────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CallbackQueryHandler(cb_venue_select, pattern=r"^venue_"))
    app.add_handler(CallbackQueryHandler(cb_alternative,  pattern=r"^(alt_|waiting|operator|other_time)"))
    app.add_handler(CallbackQueryHandler(cb_confirm,      pattern=r"^confirm_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    log.info("Бот запущен")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
