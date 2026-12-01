from pydantic import PositiveInt, SecretStr
from sqlalchemy import event
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase

class Settings(BaseSettings):
    database_url: str = "sqlite+aiosqlite:///./simrs.db"
    # Signs the session cookie. MUST be overridden in .env for any real deployment.
    secret_key: str = "dev-only-change-me"
    cookie_https_only: bool = False   # set True behind HTTPS
    target_menunggu_menit: PositiveInt | None = None
    target_diperiksa_menit: PositiveInt | None = None
    batasi_akses_unit: bool = False
    satusehat_client_id: SecretStr | None = None
    satusehat_client_secret: SecretStr | None = None
    model_config = SettingsConfigDict(env_file=".env")

settings = Settings()

engine = create_async_engine(settings.database_url, echo=False)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

class Base(DeclarativeBase):
    pass

async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
