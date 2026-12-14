from app.config import Settings


def test_railway_postgres_url_is_normalized_for_async_sqlalchemy():
    config = Settings(database_url="postgresql://user:pass@host:5432/database")
    assert config.database_url == "postgresql+asyncpg://user:pass@host:5432/database"


def test_sqlite_volume_url_is_not_changed():
    url = "sqlite+aiosqlite:////data/viralclub.db"
    assert Settings(database_url=url).database_url == url
