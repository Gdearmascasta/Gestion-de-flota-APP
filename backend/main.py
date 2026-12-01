from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from models import Vehiculo, VehiculoBase, Pedido, PedidoBase, OptimizacionResponse, ConfiguracionRuta
from optimization import get_osm_graph, optimizar_rutas
from dotenv import load_dotenv
import database
from database import PedidoDB, VehiculoDB

load_dotenv()


@asynccontextmanager
async def lifespan(app: FastAPI):
    database.configurar()
    get_osm_graph()  # precarga para que la primera optimización no espere
    yield


app = FastAPI(title="Logistics Optimization API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SesionDB = Annotated[Session, Depends(database.get_session)]


def _listar(sesion, tabla, esquema):
    filas = sesion.scalars(select(tabla).order_by(tabla.creado, tabla.id))
    return [esquema.model_validate(f, from_attributes=True) for f in filas]


def _crear(sesion, tabla, esquema, datos, msg_duplicado):
    if sesion.get(tabla, datos.id) is not None:
        raise HTTPException(status_code=400, detail=msg_duplicado)
    sesion.add(tabla(**datos.model_dump()))
    try:
        sesion.commit()
    except IntegrityError:
        sesion.rollback()
        raise HTTPException(status_code=400, detail=msg_duplicado)
    return esquema(**datos.model_dump())


def _actualizar(sesion, tabla, esquema, id_, datos, msg_no_encontrado):
    fila = sesion.get(tabla, id_)
    if fila is None:
        raise HTTPException(status_code=404, detail=msg_no_encontrado)
    for campo, valor in datos.model_dump(exclude={"id"}).items():
        setattr(fila, campo, valor)
    sesion.commit()
    return esquema.model_validate(fila, from_attributes=True)


def _eliminar(sesion, tabla, id_, msg_no_encontrado):
    fila = sesion.get(tabla, id_)
    if fila is None:
        raise HTTPException(status_code=404, detail=msg_no_encontrado)
    sesion.delete(fila)
    sesion.commit()
    return {"status": "ok"}


@app.get("/api/vehiculos", response_model=list[Vehiculo])
def get_vehiculos(sesion: SesionDB):
    return _listar(sesion, VehiculoDB, Vehiculo)

@app.post("/api/vehiculos", response_model=Vehiculo)
def create_vehiculo(vehiculo: VehiculoBase, sesion: SesionDB):
    return _crear(sesion, VehiculoDB, Vehiculo, vehiculo, f"El vehículo con ID {vehiculo.id} ya existe")

@app.put("/api/vehiculos/{vid}", response_model=Vehiculo)
def update_vehiculo(vid: str, vehiculo: VehiculoBase, sesion: SesionDB):
    return _actualizar(sesion, VehiculoDB, Vehiculo, vid, vehiculo, "Vehículo no encontrado")

@app.delete("/api/vehiculos/{vid}")
def delete_vehiculo(vid: str, sesion: SesionDB):
    return _eliminar(sesion, VehiculoDB, vid, "Vehículo no encontrado")

@app.get("/api/pedidos", response_model=list[Pedido])
def get_pedidos(sesion: SesionDB):
    return _listar(sesion, PedidoDB, Pedido)

@app.post("/api/pedidos", response_model=Pedido)
def create_pedido(pedido: PedidoBase, sesion: SesionDB):
    return _crear(sesion, PedidoDB, Pedido, pedido, f"El pedido con ID {pedido.id} ya existe")

@app.put("/api/pedidos/{pid}", response_model=Pedido)
def update_pedido(pid: str, pedido: PedidoBase, sesion: SesionDB):
    return _actualizar(sesion, PedidoDB, Pedido, pid, pedido, "Pedido no encontrado")

@app.delete("/api/pedidos/{pid}")
def delete_pedido(pid: str, sesion: SesionDB):
    return _eliminar(sesion, PedidoDB, pid, "Pedido no encontrado")

@app.post("/api/optimizar", response_model=OptimizacionResponse)
def optimizar(sesion: SesionDB, config: ConfiguracionRuta = ConfiguracionRuta()):
    vehiculos = _listar(sesion, VehiculoDB, Vehiculo)
    pedidos = _listar(sesion, PedidoDB, Pedido)

    if not vehiculos:
        raise HTTPException(status_code=400, detail="No hay vehículos disponibles para asignar")
    if not pedidos:
        raise HTTPException(status_code=400, detail="No hay pedidos para optimizar")

    resultado = optimizar_rutas(vehiculos, pedidos, config)
    return resultado

# For local testing
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
