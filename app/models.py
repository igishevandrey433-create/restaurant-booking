import uuid
from datetime import datetime
from enum import Enum as PyEnum

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Enum, Float,
    ForeignKey, Integer, String, Text, JSON, UniqueConstraint
)
from sqlalchemy.dialects.postgresql import UUID, ARRAY
from sqlalchemy.orm import DeclarativeBase, relationship
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass


# ─── Enums ───────────────────────────────────────────────────────────────────

class UserRole(str, PyEnum):
    superadmin = "superadmin"   # владелец платформы (ты)
    admin      = "admin"        # владелец/менеджер ресторана
    guest      = "guest"        # обычный гость


class BookingStatus(str, PyEnum):
    draft      = "draft"        # данные ещё собираются (в диалоге)
    confirmed  = "confirmed"    # бронь подтверждена
    attention  = "attention"    # требует проверки администратора
    delegated  = "delegated"    # передана администратору вручную
    cancelled  = "cancelled"    # отменена
    moved      = "moved"        # перенесена (создана новая бронь)
    waiting    = "waiting"      # в листе ожидания
    seated     = "seated"       # гость сел (факт посадки)
    noshow     = "noshow"       # не пришёл


class TableZone(str, PyEnum):
    hall     = "hall"           # основной зал
    terrace  = "terrace"        # веранда
    bar      = "bar"            # барная зона
    private  = "private"        # приватная комната
    common   = "common"         # общий стол


class ChannelSource(str, PyEnum):
    telegram = "telegram"
    voice    = "voice"
    web      = "web"
    manual   = "manual"         # добавил администратор вручную


# ─── Users ───────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role       = Column(Enum(UserRole), nullable=False, default=UserRole.guest)
    phone      = Column(String(20), unique=True, nullable=True)   # идентификатор гостя
    name       = Column(String(100), nullable=True)
    telegram_id = Column(BigInteger, unique=True, nullable=True)
    email      = Column(String(150), unique=True, nullable=True)
    password_hash = Column(String(255), nullable=True)            # только для admin+
    venue_id   = Column(UUID(as_uuid=True), ForeignKey("venues.id"), nullable=True)
    is_active  = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    venue    = relationship("Venue", back_populates="staff")
    bookings = relationship("Booking", back_populates="guest")


# ─── Venues ──────────────────────────────────────────────────────────────────

class Venue(Base):
    __tablename__ = "venues"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name        = Column(String(200), nullable=False)
    slug        = Column(String(100), unique=True, nullable=False)  # для URL
    address     = Column(String(300), nullable=True)
    phone       = Column(String(20), nullable=True)
    timezone    = Column(String(50), default="Europe/Moscow")
    settings    = Column(JSON, default=dict)   # рабочие часы, правила, промо
    is_active   = Column(Boolean, default=True)
    created_at  = Column(DateTime(timezone=True), server_default=func.now())

    staff   = relationship("User", back_populates="venue")
    halls   = relationship("Hall", back_populates="venue", cascade="all, delete-orphan")


# ─── Halls ───────────────────────────────────────────────────────────────────

class Hall(Base):
    __tablename__ = "halls"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    venue_id    = Column(UUID(as_uuid=True), ForeignKey("venues.id"), nullable=False)
    name        = Column(String(100), nullable=False)       # "Основной зал", "Веранда"
    zone        = Column(Enum(TableZone), default=TableZone.hall)
    floor_plan  = Column(JSON, nullable=True)               # SVG или JSON-схема зала
    capacity    = Column(Integer, default=0)
    is_active   = Column(Boolean, default=True)

    venue  = relationship("Venue", back_populates="halls")
    tables = relationship("Table", back_populates="hall", cascade="all, delete-orphan")


# ─── Tables ──────────────────────────────────────────────────────────────────

class Table(Base):
    __tablename__ = "tables"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hall_id     = Column(UUID(as_uuid=True), ForeignKey("halls.id"), nullable=False)
    number      = Column(String(20), nullable=False)        # "1", "A3", "Веранда-2"
    capacity    = Column(Integer, nullable=False)           # макс. гостей
    min_guests  = Column(Integer, default=1)
    tags        = Column(JSON, default=list)                # ["вид", "веранда", "тихо"]
    pos_x       = Column(Float, default=0.0)                # позиция на плане зала
    pos_y       = Column(Float, default=0.0)
    is_joinable = Column(Boolean, default=False)            # можно объединять со соседним
    is_bookable = Column(Boolean, default=True)
    is_active   = Column(Boolean, default=True)

    __table_args__ = (UniqueConstraint("hall_id", "number", name="uq_hall_table_number"),)

    hall     = relationship("Hall", back_populates="tables")
    bookings = relationship("Booking", back_populates="table")


# ─── Guests ──────────────────────────────────────────────────────────────────

class Guest(Base):
    __tablename__ = "guests"

    id          = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name        = Column(String(100), nullable=True)
    phone       = Column(String(20), nullable=True, index=True)
    telegram_id = Column(BigInteger, unique=True, nullable=True, index=True)
    notes       = Column(Text, nullable=True)               # предпочтения, аллергии
    visit_count = Column(Integer, default=0)
    created_at  = Column(DateTime(timezone=True), server_default=func.now())

    bookings = relationship("Booking", back_populates="guest_obj")


# ─── Bookings ────────────────────────────────────────────────────────────────

class Booking(Base):
    __tablename__ = "bookings"

    id           = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    venue_id     = Column(UUID(as_uuid=True), ForeignKey("venues.id"), nullable=False)
    table_id     = Column(UUID(as_uuid=True), ForeignKey("tables.id"), nullable=True)
    guest_id     = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    guest_obj_id = Column(UUID(as_uuid=True), ForeignKey("guests.id"), nullable=True)

    # Данные брони
    guest_name   = Column(String(100), nullable=True)       # имя из диалога
    guest_phone  = Column(String(20), nullable=True)
    guests_count = Column(Integer, nullable=False, default=2)
    start_at     = Column(DateTime(timezone=True), nullable=False)
    end_at       = Column(DateTime(timezone=True), nullable=False)
    occasion     = Column(String(100), nullable=True)       # "день рождения", "корпоратив"
    wishes       = Column(Text, nullable=True)

    # Метаданные
    status       = Column(Enum(BookingStatus), default=BookingStatus.draft, index=True)
    source       = Column(Enum(ChannelSource), default=ChannelSource.web)
    extra_tables = Column(JSON, default=list)               # UUID объединённых столов
    transcript   = Column(Text, nullable=True)              # транскрипт звонка/диалога
    admin_note   = Column(Text, nullable=True)
    reminded_24h = Column(Boolean, default=False)
    reminded_2h  = Column(Boolean, default=False)
    created_at   = Column(DateTime(timezone=True), server_default=func.now())
    updated_at   = Column(DateTime(timezone=True), onupdate=func.now())

    table     = relationship("Table", back_populates="bookings")
    guest     = relationship("User", back_populates="bookings")
    guest_obj = relationship("Guest", back_populates="bookings")


# ─── Waiting list ─────────────────────────────────────────────────────────────

class WaitingEntry(Base):
    __tablename__ = "waiting_list"

    id           = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    venue_id     = Column(UUID(as_uuid=True), ForeignKey("venues.id"), nullable=False)
    guest_name   = Column(String(100), nullable=True)
    guest_phone  = Column(String(20), nullable=True)
    telegram_id  = Column(BigInteger, nullable=True)
    guests_count = Column(Integer, default=2)
    desired_date = Column(DateTime(timezone=True), nullable=False)
    zone_pref    = Column(Enum(TableZone), nullable=True)
    is_notified  = Column(Boolean, default=False)
    is_active    = Column(Boolean, default=True)
    created_at   = Column(DateTime(timezone=True), server_default=func.now())
