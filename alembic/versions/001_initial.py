"""Initial schema

Revision ID: 001
Revises:
Create Date: 2026-06-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # users
    op.create_table('users',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('role', sa.Enum('superadmin','admin','guest', name='userrole'), nullable=False),
        sa.Column('phone', sa.String(20), unique=True, nullable=True),
        sa.Column('name', sa.String(100), nullable=True),
        sa.Column('telegram_id', sa.BigInteger(), unique=True, nullable=True),
        sa.Column('email', sa.String(150), unique=True, nullable=True),
        sa.Column('password_hash', sa.String(255), nullable=True),
        sa.Column('venue_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('is_active', sa.Boolean(), default=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # venues
    op.create_table('venues',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('slug', sa.String(100), unique=True, nullable=False),
        sa.Column('address', sa.String(300), nullable=True),
        sa.Column('phone', sa.String(20), nullable=True),
        sa.Column('timezone', sa.String(50), default='Europe/Moscow'),
        sa.Column('settings', postgresql.JSON(), default=dict),
        sa.Column('is_active', sa.Boolean(), default=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # halls
    op.create_table('halls',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('venue_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('venues.id'), nullable=False),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('zone', sa.Enum('hall','terrace','bar','private','common', name='tablezone'), default='hall'),
        sa.Column('floor_plan', postgresql.JSON(), nullable=True),
        sa.Column('capacity', sa.Integer(), default=0),
        sa.Column('is_active', sa.Boolean(), default=True),
    )

    # tables
    op.create_table('tables',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('hall_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('halls.id'), nullable=False),
        sa.Column('number', sa.String(20), nullable=False),
        sa.Column('capacity', sa.Integer(), nullable=False),
        sa.Column('min_guests', sa.Integer(), default=1),
        sa.Column('tags', postgresql.JSON(), default=list),
        sa.Column('pos_x', sa.Float(), default=0.0),
        sa.Column('pos_y', sa.Float(), default=0.0),
        sa.Column('is_joinable', sa.Boolean(), default=False),
        sa.Column('is_bookable', sa.Boolean(), default=True),
        sa.Column('is_active', sa.Boolean(), default=True),
        sa.UniqueConstraint('hall_id', 'number', name='uq_hall_table_number'),
    )

    # guests
    op.create_table('guests',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('name', sa.String(100), nullable=True),
        sa.Column('phone', sa.String(20), nullable=True, index=True),
        sa.Column('telegram_id', sa.BigInteger(), unique=True, nullable=True, index=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('visit_count', sa.Integer(), default=0),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # bookings
    op.create_table('bookings',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('venue_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('venues.id'), nullable=False),
        sa.Column('table_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tables.id'), nullable=True),
        sa.Column('guest_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('guest_obj_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('guests.id'), nullable=True),
        sa.Column('guest_name', sa.String(100), nullable=True),
        sa.Column('guest_phone', sa.String(20), nullable=True),
        sa.Column('guests_count', sa.Integer(), nullable=False, default=2),
        sa.Column('start_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('end_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('occasion', sa.String(100), nullable=True),
        sa.Column('wishes', sa.Text(), nullable=True),
        sa.Column('status', sa.Enum(
            'draft','confirmed','attention','delegated',
            'cancelled','moved','waiting','seated','noshow',
            name='bookingstatus'), default='draft', index=True),
        sa.Column('source', sa.Enum('telegram','voice','web','manual', name='channelsource'), default='web'),
        sa.Column('extra_tables', postgresql.JSON(), default=list),
        sa.Column('transcript', sa.Text(), nullable=True),
        sa.Column('admin_note', sa.Text(), nullable=True),
        sa.Column('reminded_24h', sa.Boolean(), default=False),
        sa.Column('reminded_2h', sa.Boolean(), default=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), onupdate=sa.func.now()),
    )

    # waiting_list
    op.create_table('waiting_list',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('venue_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('venues.id'), nullable=False),
        sa.Column('guest_name', sa.String(100), nullable=True),
        sa.Column('guest_phone', sa.String(20), nullable=True),
        sa.Column('telegram_id', sa.BigInteger(), nullable=True),
        sa.Column('guests_count', sa.Integer(), default=2),
        sa.Column('desired_date', sa.DateTime(timezone=True), nullable=False),
        sa.Column('zone_pref', sa.Enum('hall','terrace','bar','private','common', name='tablezone'), nullable=True),
        sa.Column('is_notified', sa.Boolean(), default=False),
        sa.Column('is_active', sa.Boolean(), default=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # FK: users.venue_id → venues.id
    op.create_foreign_key('fk_users_venue', 'users', 'venues', ['venue_id'], ['id'])


def downgrade():
    op.drop_table('waiting_list')
    op.drop_table('bookings')
    op.drop_table('guests')
    op.drop_table('tables')
    op.drop_table('halls')
    op.drop_table('venues')
    op.drop_table('users')
    op.execute('DROP TYPE IF EXISTS bookingstatus')
    op.execute('DROP TYPE IF EXISTS channelsource')
    op.execute('DROP TYPE IF EXISTS tablezone')
    op.execute('DROP TYPE IF EXISTS userrole')
