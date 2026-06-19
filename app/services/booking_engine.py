"""
Движок правил бронирования.
Вся логика доступности — здесь. LLM/AI только собирает данные и общается.
Решения принимает этот модуль.
"""
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Booking, BookingStatus, Hall, Table, WaitingEntry


# ─── Константы ────────────────────────────────────────────────────────────────

MIN_BOOKING_AHEAD_MINUTES = 30      # минимум за сколько минут можно бронировать
DEFAULT_DURATION_HOURS    = 2.0     # стандартная длительность визита
BIRTHDAY_DURATION_HOURS   = 3.0     # день рождения
LARGE_GROUP_THRESHOLD     = 10      # компании от этого числа → передать администратору
ATTENTION_THRESHOLD       = 7       # компании от этого числа → флаг "требует внимания"


# ─── Проверка доступности ─────────────────────────────────────────────────────

async def find_available_tables(
    db: AsyncSession,
    venue_id: UUID,
    start_at: datetime,
    end_at: datetime,
    guests_count: int,
    hall_id: Optional[UUID] = None,
    tags: Optional[list[str]] = None,
) -> list[Table]:
    """
    Возвращает список подходящих свободных столов.
    Учитывает: вместимость, пересечение броней, зону, теги.
    """
    # Столы занятые в нужный интервал
    busy_subq = (
        select(Booking.table_id)
        .where(
            and_(
                Booking.venue_id == venue_id,
                Booking.status.in_([
                    BookingStatus.confirmed,
                    BookingStatus.attention,
                    BookingStatus.seated,
                ]),
                Booking.start_at < end_at,
                Booking.end_at   > start_at,
            )
        )
        .scalar_subquery()
    )

    query = (
        select(Table)
        .join(Hall, Table.hall_id == Hall.id)
        .where(
            and_(
                Hall.venue_id    == venue_id,
                Table.is_bookable == True,
                Table.is_active   == True,
                Table.capacity   >= guests_count,
                Table.id.not_in(busy_subq),
            )
        )
    )

    if hall_id:
        query = query.where(Table.hall_id == hall_id)

    if tags:
        # Стол должен содержать хотя бы один из запрошенных тегов
        from sqlalchemy import cast
        from sqlalchemy.dialects.postgresql import JSONB
        for tag in tags:
            query = query.where(
                cast(Table.tags, JSONB).contains([tag])
            )

    # Сортировка: сначала столы с минимальной избыточной вместимостью
    # (не отдаём стол на 10 паре, если есть на 2–3)
    query = query.order_by(Table.capacity.asc())

    result = await db.execute(query)
    return result.scalars().all()


async def check_slot_available(
    db: AsyncSession,
    table_id: UUID,
    start_at: datetime,
    end_at: datetime,
    exclude_booking_id: Optional[UUID] = None,
) -> bool:
    """Проверяет конкретный стол в конкретный интервал."""
    query = select(Booking.id).where(
        and_(
            Booking.table_id == table_id,
            Booking.status.in_([
                BookingStatus.confirmed,
                BookingStatus.attention,
                BookingStatus.seated,
            ]),
            Booking.start_at < end_at,
            Booking.end_at   > start_at,
        )
    )
    if exclude_booking_id:
        query = query.where(Booking.id != exclude_booking_id)

    result = await db.execute(query)
    return result.first() is None


async def find_alternative_slots(
    db: AsyncSession,
    venue_id: UUID,
    desired_start: datetime,
    guests_count: int,
    duration_hours: float = DEFAULT_DURATION_HOURS,
    search_window_hours: int = 4,
) -> list[dict]:
    """
    Ищет ближайшие свободные слоты до/после желаемого времени.
    Возвращает до 2 альтернатив.
    """
    alternatives = []
    step = timedelta(minutes=30)
    window = timedelta(hours=search_window_hours)

    for direction in [-1, 1]:  # сначала раньше, потом позже
        candidate = desired_start + direction * step
        limit = desired_start + direction * window

        while (direction == -1 and candidate >= limit) or \
              (direction == 1  and candidate <= limit):

            end_candidate = candidate + timedelta(hours=duration_hours)
            tables = await find_available_tables(
                db, venue_id, candidate, end_candidate, guests_count
            )
            if tables:
                alternatives.append({
                    "start_at": candidate,
                    "end_at":   end_candidate,
                    "table":    tables[0],
                })
                break
            candidate += direction * step

    return alternatives[:2]


# ─── Валидация параметров ─────────────────────────────────────────────────────

def validate_booking_time(start_at: datetime) -> Optional[str]:
    """Проверяет минимальное окно бронирования."""
    delta = start_at - datetime.utcnow()
    if delta.total_seconds() < MIN_BOOKING_AHEAD_MINUTES * 60:
        return (
            f"Онлайн-бронь открывается минимум за {MIN_BOOKING_AHEAD_MINUTES} минут. "
            "Для более раннего времени позвоните или напишите администратору."
        )
    return None


def calc_booking_duration(guests_count: int, occasion: Optional[str]) -> float:
    """Определяет длительность визита по параметрам."""
    if occasion and any(w in occasion.lower() for w in ["день рождения", "др", "birthday"]):
        return BIRTHDAY_DURATION_HOURS
    if guests_count >= LARGE_GROUP_THRESHOLD:
        return BIRTHDAY_DURATION_HOURS  # крупные компании — 3ч
    if guests_count >= ATTENTION_THRESHOLD:
        return BIRTHDAY_DURATION_HOURS
    return DEFAULT_DURATION_HOURS


def get_booking_status(guests_count: int) -> BookingStatus:
    """Автоматически определяет статус новой брони по количеству гостей."""
    if guests_count >= LARGE_GROUP_THRESHOLD:
        return BookingStatus.delegated   # передать администратору
    if guests_count >= ATTENTION_THRESHOLD:
        return BookingStatus.attention   # требует проверки
    return BookingStatus.confirmed       # авто-подтверждение


# ─── Отмена и перенос ─────────────────────────────────────────────────────────

async def cancel_booking(
    db: AsyncSession,
    booking: Booking,
    reason: Optional[str] = None,
) -> Booking:
    booking.status = BookingStatus.cancelled
    if reason:
        booking.admin_note = reason
    await db.flush()

    # Активировать лист ожидания на освободившийся слот
    await _notify_waiting_list(db, booking)
    return booking


async def move_booking(
    db: AsyncSession,
    booking: Booking,
    new_start: datetime,
    new_end: datetime,
    new_table_id: Optional[UUID] = None,
) -> Booking:
    """Переносит бронь на новое время. Старая помечается как moved."""
    table_id = new_table_id or booking.table_id

    if not await check_slot_available(db, table_id, new_start, new_end, booking.id):
        raise ValueError("Выбранный слот уже занят")

    booking.status   = BookingStatus.moved
    old_status       = get_booking_status(booking.guests_count)

    # Создаём новую бронь
    new_booking = Booking(
        venue_id     = booking.venue_id,
        table_id     = table_id,
        guest_id     = booking.guest_id,
        guest_obj_id = booking.guest_obj_id,
        guest_name   = booking.guest_name,
        guest_phone  = booking.guest_phone,
        guests_count = booking.guests_count,
        start_at     = new_start,
        end_at       = new_end,
        occasion     = booking.occasion,
        wishes       = booking.wishes,
        status       = old_status,
        source       = booking.source,
    )
    db.add(new_booking)
    await db.flush()
    return new_booking


# ─── Лист ожидания ────────────────────────────────────────────────────────────

async def _notify_waiting_list(db: AsyncSession, freed_booking: Booking):
    """
    Находит подходящие записи в листе ожидания после освобождения стола.
    Помечает их для уведомления (реальная отправка — в сервисе уведомлений).
    """
    result = await db.execute(
        select(WaitingEntry).where(
            and_(
                WaitingEntry.venue_id    == freed_booking.venue_id,
                WaitingEntry.is_active   == True,
                WaitingEntry.is_notified == False,
                WaitingEntry.desired_date >= freed_booking.start_at,
                WaitingEntry.desired_date <= freed_booking.end_at,
                WaitingEntry.guests_count <= (
                    select(Table.capacity)
                    .where(Table.id == freed_booking.table_id)
                    .scalar_subquery()
                ),
            )
        ).limit(3)
    )
    entries = result.scalars().all()
    for entry in entries:
        entry.is_notified = True  # сервис уведомлений подхватит
    await db.flush()
