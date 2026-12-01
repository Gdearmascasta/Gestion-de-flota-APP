import os
import time

from sqlalchemy import BigInteger, Float, Integer, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

URL_LOCAL = "sqlite:///./flota.db"


class Base(DeclarativeBase):
    pass


class VehiculoDB(Base):
    __tablename__ = "vehiculos"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    capacidad: Mapped[int] = mapped_column(Integer)
    latitud: Mapped[float] = mapped_column(Float)
    longitud: Mapped[float] = mapped_column(Float)
    # El optimizador recorre los vehículos en orden de alta.
    creado: Mapped[int] = mapped_column(BigInteger, default=time.time_ns)


class PedidoDB(Base):
    __tablename__ = "pedidos"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    demanda: Mapped[int] = mapped_column(Integer)
    latitud: Mapped[float] = mapped_column(Float)
    longitud: Mapped[float] = mapped_column(Float)
    creado: Mapped[int] = mapped_column(BigInteger, default=time.time_ns)


SessionLocal = None


def normalizar_url(url):
    # Neon, Supabase y Render entregan postgres:// o postgresql://; SQLAlchemy necesita el driver explícito.
    for prefijo in ("postgres://", "postgresql://"):
        if url.startswith(prefijo):
            return "postgresql+psycopg://" + url[len(prefijo):]
    return url


def configurar(url=None):
    global SessionLocal
    url = normalizar_url(url or os.environ.get("DATABASE_URL") or URL_LOCAL)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, pool_pre_ping=True, connect_args=connect_args)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    return engine


def get_session():
    with SessionLocal() as session:
        yield session
