from datetime import datetime, timedelta
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, require_admin
from app.database import get_db
from app.models import Booking, BookingStatus, ChannelSource, Guest, User
from app.services.booking_engine import (
    calc_booking_duration, cancel_booking, check_slot_available,
    find_alternative_slots, find_available_tables, get_booking_status,
    move_booking, validate_booking_time,
)

router = APIRouter(prefix="/bookings", tags=["bookings"])


# ─── Schemas ──────────────────────────────────────────────────────────────────

class BookingCreate(BaseModel):
    venue_id:     UUID
    table_id:     Optional[UUID] = None   # None = система выбирает сама
    guest_name:   str
    guest_phone:  Optional[str] = None
    guests_count: int
    start_at:     datetime
    duration_hours: Optional[float] = None
    occasion:     Optional[str] = None
    wishes:       Optional[str] = None
    source:       ChannelSource = ChannelSource.web
    hall_id:      Optional[UUID] = None
    tags:         Optional[List[str]] = None


class BookingOut(BaseModel):
    id:           UUID
    venue_id:     UUID
    table_id:     Optional[UUID]
    guest_name:   Optional[str]
    guest_phone:  Optional[str]
    guests_count: int
    start_at:     datetime
    end_at:       datetime
    occasion:     Optional[str]
    status:       BookingStatus
    source:       ChannelSource
    created_at:   datetime

    class Config:
        from_attributes = True


class BookingMove(BaseModel):
    new_start:    datetime
    new_end:      Optional[datetime] = None
    new_table_id: Optional[UUID] = None


class SlotCheck(BaseModel):
    venue_id:     UUID
    guests_count: int
    start_at:     datetime
    duration_hours: float = 2.0
    hall_id:      Optional[UUID] = None
    tags:         Optional[List[str]] = None


# ─── Endpoints ────────────────────────────────────────────────────────────────

@router.post("/check-availability")
async def check_availability(data: SlotCheck, db: AsyncSession = Depends(get_db)):
    """
    Проверяет доступность — основной эндпоинт для AI-ботов.
    Возвращает: доступные столы + альтернативы если ничего нет.
    """
    end_at = data.start_at + timedelta(hours=data.duration_hours)

    # Валидация времени
    error = validate_booking_time(data.start_at)
    if error:
        return {"available": False, "reason": error, "tables": [], "alternatives": []}

    tables = await find_available_tables(
        db, data.venue_id, data.start_at, end_at,
        data.guests_count, data.hall_id, data.tags
    )

    if tables:
        return {
            "available":    True,
            "tables":       [{"id": str(t.id), "number": t.number, "capacity": t.capacity, "tags": t.tags} for t in tables],
            "alternatives": [],
        }

    # Ничего нет — ищем альтернативы
    alternatives = await find_alternative_slots(
        db, data.venue_id, data.start_at, data.guests_count, data.duration_hours
    )
    return {
        "available":    False,
        "reason":       "Нет свободных столов на выбранное время",
        "tables":       [],
        "alternatives": [
            {
                "start_at": a["start_at"].isoformat(),
                "end_at":   a["end_at"].isoformat(),
                "table":    {"id": str(a["table"].id), "number": a["table"].number},
            }
            for a in alternatives
        ],
    }


@router.post("/", response_model=BookingOut)
async def create_booking(data: BookingCreate, db: AsyncSession = Depends(get_db)):
    """Создать бронь. Работает из бота, веба, голоса."""
    duration = data.duration_hours or calc_booking_duration(data.guests_count, data.occasion)
    end_at   = data.start_at + timedelta(hours=duration)

    # Валидация времени
    error = validate_booking_time(data.start_at)
    if error:
        raise HTTPException(status_code=400, detail=error)

    # Выбор стола
    table_id = data.table_id
    if not table_id:
        tables = await find_available_tables(
            db, data.venue_id, data.start_at, end_at,
            data.guests_count, data.hall_id, data.tags
        )
        if not tables:
            raise HTTPException(status_code=409, detail="Нет свободных столов")
        table_id = tables[0].id
    else:
        # Явный стол — проверяем
        if not await check_slot_available(db, table_id, data.start_at, end_at):
            raise HTTPException(status_code=409, detail="Стол уже занят на это время")

    # Найти или создать гостя
    guest_obj = None
    if data.guest_phone:
        result = await db.execute(select(Guest).where(Guest.phone == data.guest_phone))
        guest_obj = result.scalar_one_or_none()
        if not guest_obj:
            guest_obj = Guest(name=data.guest_name, phone=data.guest_phone)
            db.add(guest_obj)
            await db.flush()
        else:
            guest_obj.visit_count += 1

    booking = Booking(
        venue_id     = data.venue_id,
        table_id     = table_id,
        guest_obj_id = guest_obj.id if guest_obj else None,
        guest_name   = data.guest_name,
        guest_phone  = data.guest_phone,
        guests_count = data.guests_count,
        start_at     = data.start_at,
        end_at       = end_at,
        occasion     = data.occasion,
        wishes       = data.wishes,
        status       = get_booking_status(data.guests_count),
        source       = data.source,
    )
    db.add(booking)
    await db.flush()
    return booking


@router.get("/", response_model=List[BookingOut])
async def list_bookings(
    venue_id: UUID,
    date: Optional[datetime] = None,
    status: Optional[BookingStatus] = None,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Список броней для админ-панели."""
    query = select(Booking).where(Booking.venue_id == venue_id)
    if date:
        day_start = date.replace(hour=0, minute=0, second=0)
        day_end   = date.replace(hour=23, minute=59, second=59)
        query = query.where(Booking.start_at.between(day_start, day_end))
    if status:
        query = query.where(Booking.status == status)
    query = query.order_by(Booking.start_at)
    result = await db.execute(query)
    return result.scalars().all()


@router.patch("/{booking_id}/cancel", response_model=BookingOut)
async def cancel(
    booking_id: UUID,
    reason: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")
    if booking.status in (BookingStatus.cancelled, BookingStatus.seated):
        raise HTTPException(status_code=400, detail=f"Нельзя отменить бронь со статусом {booking.status}")
    return await cancel_booking(db, booking, reason)


@router.patch("/{booking_id}/move", response_model=BookingOut)
async def move(booking_id: UUID, data: BookingMove, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Booking).where(Booking.id == booking_id))
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")

    duration = (booking.end_at - booking.start_at).total_seconds() / 3600
    new_end  = data.new_end or (data.new_start + timedelta(hours=duration))

    try:
        return await move_booking(db, booking, data.new_start, new_end, data.new_table_id)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
