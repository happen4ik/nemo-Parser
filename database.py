from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, DeclarativeBase

DATABASE_URL = "sqlite:///./data/prices.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _register_unicode_functions(dbapi_connection, connection_record):
    """Регистрируем py_lower — Python-функцию для юникодного перевода в нижний регистр.
    SQLite встроенный LOWER() работает только для ASCII, кириллицу не переводит."""
    dbapi_connection.create_function(
        "py_lower", 1,
        lambda x: x.casefold() if isinstance(x, str) else x
    )
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    import os
    os.makedirs("data", exist_ok=True)
    from models import PriceItem, SupplierMapping, SupplierSettings, AgentConfig, EmailNotification, UserEmailSettings  # noqa: F401
    Base.metadata.create_all(bind=engine)

    from sqlalchemy import text
    with engine.connect() as conn:
        for sql in [
            "ALTER TABLE price_items ADD COLUMN retail_price REAL",
            "ALTER TABLE price_items ADD COLUMN currency TEXT",
            "ALTER TABLE supplier_mappings ADD COLUMN col_retail_price TEXT DEFAULT ''",
            # agent_configs columns (added in later version)
            "ALTER TABLE agent_configs ADD COLUMN col_retail_price TEXT DEFAULT ''",
            "ALTER TABLE agent_configs ADD COLUMN fail_count INTEGER DEFAULT 0",
            "ALTER TABLE agent_configs ADD COLUMN default_currency TEXT DEFAULT ''",
        ]:
            try:
                conn.execute(text(sql))
                conn.commit()
            except Exception:
                pass  # column already exists
