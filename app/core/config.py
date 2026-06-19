from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str = "postgresql+asyncpg://user:password@localhost:5432/restaurant_booking"

    # Auth
    SECRET_KEY: str = "change-me-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 дней

    # App
    DEBUG: bool = False
    APP_NAME: str = "Restaurant Booking API"

    # Telegram (для уведомлений)
    TELEGRAM_BOT_TOKEN: str = ""

    # Yandex (для голоса, опционально)
    YC_API_KEY: str = ""
    YC_FOLDER_ID: str = ""

    class Config:
        env_file = ".env"


settings = Settings()
