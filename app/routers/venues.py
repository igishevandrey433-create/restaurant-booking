from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import require_admin, require_superadmin
from app.database import get_db
from app.models import Hall, Table, TableZone, User, Venue

router = APIRouter(prefix="/venues", tags=["venues"])

class TableIn(BaseModel):
    number: str
    capacity: int
    min_guests: int = 1
    tags: List[str] = []
    pos_x: float = 0.0
    pos_y: float = 0.0
    is_joinable: bool = False

class HallIn(BaseModel):
    name: str
    zone: TableZone = TableZone.hall
    tables: List[TableIn] = []

class VenueCreate(BaseModel):
    name: str
    slug: str
    address: str = ""
    phone: str = ""
    timezone: str = "Europe/Moscow"
    settings: dict = {}

class TableOut(BaseModel):
    id: UUID
    number: str
    capacity: int
    tags: List[str]
    pos_x: float
    pos_y: float
    is_joinable: bool
    is_active: bool
    class Config:
        from_attributes = True

class HallOut(BaseModel):
    id: UUID
    name: str
    zone: TableZone
    tables: List[TableOut] = []
    class Config:
        from_attributes = True

class VenueOut(BaseModel):
    id: UUID
    name: str
    slug: str
    address: str = ""
    phone: str = ""
    halls: List[HallOut] = []
    class Config:
        from_attributes = True

async def get_venue_with_halls(db, venue_id=None, slug=None):
    q = select(Venue).options(selectinload(Venue.halls).selectinload(Hall.tables))
    if venue_id:
        q = q.where(Venue.id == venue_id)
    if slug:
        q = q.where(Venue.slug == slug)
    r = await db.execute(q)
    return r.scalar_one_or_none()

@router.get("/", response_model=List[VenueOut])
async def list_venues(db: AsyncSession = Depends(get_db)):
    r = await db.execute(select(Venue).where(Venue.is_active == True).options(selectinload(Venue.halls).selectinload(Hall.tables)))
    return r.scalars().all()

@router.get("/{venue_id}", response_model=VenueOut)
async def get_venue(venue_id: UUID, db: AsyncSession = Depends(get_db)):
    venue = await get_venue_with_halls(db, venue_id=venue_id)
    if not venue:
        raise HTTPException(status_code=404, detail="Заведение не найдено")
    return venue

@router.post("/", response_model=VenueOut)
async def create_venue(data: VenueCreate, db: AsyncSession = Depends(get_db), _: User = Depends(require_superadmin)):
    venue = Venue(**data.model_dump())
    db.add(venue)
    await db.flush()
    return await get_venue_with_halls(db, venue_id=venue.id)

@router.post("/{venue_id}/halls")
async def add_hall(venue_id: UUID, data: HallIn, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    hall = Hall(venue_id=venue_id, name=data.name, zone=data.zone)
    db.add(hall)
    await db.flush()
    for t in data.tables:
        db.add(Table(hall_id=hall.id, **t.model_dump()))
    await db.flush()
    return {"id": str(hall.id), "name": hall.name}

@router.patch("/{venue_id}/tables/{table_id}")
async def update_table(venue_id: UUID, table_id: UUID, data: dict, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    r = await db.execute(select(Table).where(Table.id == table_id))
    table = r.scalar_one_or_none()
    if not table:
        raise HTTPException(status_code=404, detail="Стол не найден")
    for key, value in data.items():
        if key in {"pos_x","pos_y","tags","capacity","min_guests","is_bookable","is_joinable","number"}:
            setattr(table, key, value)
    await db.flush()
    return {"ok": True}
