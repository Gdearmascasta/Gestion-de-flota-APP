import sys
from pathlib import Path

import networkx as nx
import pytest
import requests
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import database  # noqa: E402
import main  # noqa: E402
import optimization  # noqa: E402

ORIGINAL_GET_OSM_GRAPH = optimization.get_osm_graph


def _grafo_lineal():
    # Cuatro nodos en línea recta sobre Cartagena, 1 km entre cada par.
    G = nx.MultiDiGraph(crs="epsg:4326")
    coords = [(10.39, -75.48), (10.40, -75.48), (10.41, -75.48), (10.42, -75.48)]
    for n, (lat, lon) in enumerate(coords):
        G.add_node(n, y=lat, x=lon)
    for a in range(len(coords) - 1):
        for u, v in ((a, a + 1), (a + 1, a)):
            G.add_edge(u, v, length=1000.0, travel_time=60.0)
    return G


@pytest.fixture
def url_db(tmp_path):
    return f"sqlite:///{tmp_path / 'flota.db'}"


@pytest.fixture
def client(monkeypatch, url_db):
    database.configurar(url_db)
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    monkeypatch.setattr(optimization, "get_osm_graph", _grafo_lineal)
    monkeypatch.setattr(optimization, "obtener_barrio_nominatim", lambda lat, lon: f"Barrio {lat}")
    return TestClient(main.app)


def _vehiculo(client, vid, capacidad, lat=10.39):
    return client.post("/api/vehiculos", json={"id": vid, "capacidad": capacidad, "latitud": lat, "longitud": -75.48})


def _pedido(client, pid, demanda, lat):
    return client.post("/api/pedidos", json={"id": pid, "demanda": demanda, "latitud": lat, "longitud": -75.48})


def test_crud_vehiculo(client):
    assert _vehiculo(client, "V1", 10).status_code == 200
    r = _vehiculo(client, "V1", 10)
    assert r.status_code == 400
    assert r.json()["detail"] == "El vehículo con ID V1 ya existe"
    assert client.put("/api/vehiculos/V1", json={"id": "V1", "capacidad": 20, "latitud": 10.4, "longitud": -75.4}).json()["capacidad"] == 20
    assert client.delete("/api/vehiculos/V1").json() == {"status": "ok"}
    assert client.delete("/api/vehiculos/V1").status_code == 404
    assert client.get("/api/vehiculos").json() == []


def test_crud_pedido(client):
    assert _pedido(client, "P1", 3, 10.40).status_code == 200
    assert _pedido(client, "P1", 3, 10.40).status_code == 400
    assert client.put("/api/pedidos/P1", json={"id": "P1", "demanda": 7, "latitud": 10.4, "longitud": -75.4}).json()["demanda"] == 7
    assert client.put("/api/pedidos/X", json={"id": "X", "demanda": 1, "latitud": 0, "longitud": 0}).status_code == 404
    assert [p["id"] for p in client.get("/api/pedidos").json()] == ["P1"]


def test_optimizar_sin_datos(client):
    r = client.post("/api/optimizar", json={})
    assert r.status_code == 400
    assert r.json()["detail"] == "No hay vehículos disponibles para asignar"
    _vehiculo(client, "V1", 10)
    r = client.post("/api/optimizar", json={})
    assert r.json()["detail"] == "No hay pedidos para optimizar"


def test_optimizar_asigna_por_vecino_mas_cercano(client):
    _vehiculo(client, "V1", 10)
    _pedido(client, "P_lejos", 4, 10.42)
    _pedido(client, "P_cerca", 4, 10.40)

    r = client.post("/api/optimizar", json={})

    assert r.status_code == 200
    data = r.json()
    assert data["vehiculos_usados"] == 1
    ruta = data["rutas"][0]
    assert ruta["pedidos"] == ["P_cerca (4u)", "P_lejos (4u)"]
    assert ruta["carga_total"] == 8
    assert ruta["distancia"] == pytest.approx(3.0)
    assert ruta["tiempo_ruta"] == pytest.approx(3.0)
    assert ruta["barrios"] == ["Barrio 10.4", "Barrio 10.42"]
    assert ruta["coordenadas"][0] == [10.39, -75.48]
    assert ruta["coordenadas"][-1] == [10.42, -75.48]
    assert data["distancia_total"] == pytest.approx(3.0)


def test_optimizar_reparte_pedido_entre_vehiculos(client):
    _vehiculo(client, "V1", 5)
    _vehiculo(client, "V2", 5)
    _pedido(client, "P1", 8, 10.40)

    data = client.post("/api/optimizar", json={}).json()

    assert [r["pedidos"] for r in data["rutas"]] == [["P1 (5u)"], ["P1 (3u)"]]
    assert data["vehiculos_usados"] == 2


def test_optimizar_capacidad_insuficiente(client):
    _vehiculo(client, "V1", 2)
    _pedido(client, "P1", 5, 10.40)

    r = client.post("/api/optimizar", json={})

    assert r.status_code == 400
    assert "capacidad suficiente" in r.json()["detail"]


def test_asignacion_usa_distancia_por_calle(client, monkeypatch):
    # A está más cerca en línea recta, pero por calle B queda a 500 m y A a 5,5 km.
    G = nx.MultiDiGraph(crs="epsg:4326")
    G.add_node(0, y=10.390, x=-75.48)
    G.add_node(1, y=10.395, x=-75.48)
    G.add_node(2, y=10.400, x=-75.48)
    for u, v, largo in ((0, 2, 500.0), (2, 1, 5000.0), (0, 1, 6000.0)):
        G.add_edge(u, v, length=largo, travel_time=largo / 10)
        G.add_edge(v, u, length=largo, travel_time=largo / 10)
    monkeypatch.setattr(optimization, "get_osm_graph", lambda: G)
    _vehiculo(client, "V1", 10, lat=10.390)
    _pedido(client, "A", 1, 10.395)
    _pedido(client, "B", 1, 10.400)

    ruta = client.post("/api/optimizar", json={}).json()["rutas"][0]

    assert ruta["pedidos"] == ["B (1u)", "A (1u)"]
    assert ruta["distancia"] == pytest.approx(5.5)


class _RespuestaTomTom:
    status_code = 200

    def __init__(self, viaje_s=600, retraso_s=120):
        self.viaje_s = viaje_s
        self.retraso_s = retraso_s

    def json(self):
        resumen = {"lengthInMeters": 3100, "travelTimeInSeconds": self.viaje_s, "trafficDelayInSeconds": self.retraso_s}
        return {"routes": [{"summary": resumen}]}


def test_tomtom_ajusta_tiempo_con_trafico(client, monkeypatch):
    llamadas = []

    def falso_get(url, params=None, timeout=None, **kwargs):
        llamadas.append((url, params))
        return _RespuestaTomTom()

    monkeypatch.setenv("TOMTOM_API_KEY", "clave-test")
    monkeypatch.setattr(optimization.requests, "get", falso_get)
    _vehiculo(client, "V1", 10)
    _pedido(client, "P1", 4, 10.40)
    _pedido(client, "P2", 4, 10.42)

    data = client.post("/api/optimizar", json={}).json()

    ruta = data["rutas"][0]
    assert ruta["tiempo_ruta"] == pytest.approx(10.0)
    assert ruta["retraso_trafico_min"] == pytest.approx(2.0)
    assert ruta["fuente_tiempo"] == "tomtom"
    assert ruta["distancia"] == pytest.approx(3.0)
    assert "Tráfico" in ruta["factores_penalizacion"]  # 2 de 10 min es retraso
    assert data["tiempo_estimado"] == pytest.approx(10.0)
    url, params = llamadas[0]
    assert url == "https://api.tomtom.com/routing/1/calculateRoute/10.39,-75.48:10.4,-75.48:10.42,-75.48/json"
    assert params["key"] == "clave-test"
    assert params["traffic"] == "true"


def test_tomtom_caido_usa_tiempos_osm(client, monkeypatch):
    def falso_get(*args, **kwargs):
        raise requests.ConnectionError("sin red")

    monkeypatch.setenv("TOMTOM_API_KEY", "clave-test")
    monkeypatch.setattr(optimization.requests, "get", falso_get)
    _vehiculo(client, "V1", 10)
    _pedido(client, "P1", 4, 10.40)

    ruta = client.post("/api/optimizar", json={}).json()["rutas"][0]

    assert ruta["tiempo_ruta"] == pytest.approx(1.0)
    assert ruta["fuente_tiempo"] == "osm"
    assert ruta["retraso_trafico_min"] == 0.0


def test_datos_sobreviven_reinicio(client, url_db):
    _vehiculo(client, "V2", 5)
    _vehiculo(client, "V1", 8)
    _pedido(client, "P1", 3, 10.40)
    client.put("/api/vehiculos/V2", json={"id": "V2", "capacidad": 6, "latitud": 10.39, "longitud": -75.48})

    database.configurar(url_db)  # simula un reinicio del servidor

    vehiculos = client.get("/api/vehiculos").json()
    assert [(v["id"], v["capacidad"]) for v in vehiculos] == [("V2", 6), ("V1", 8)]
    assert client.get("/api/pedidos").json() == [{"id": "P1", "demanda": 3, "latitud": 10.40, "longitud": -75.48}]


@pytest.mark.parametrize("entrada, esperada", [
    ("postgres://u:p@host/db?sslmode=require", "postgresql+psycopg://u:p@host/db?sslmode=require"),
    ("postgresql://u:p@host:5432/db", "postgresql+psycopg://u:p@host:5432/db"),
    ("postgresql+psycopg://u:p@host/db", "postgresql+psycopg://u:p@host/db"),
    ("sqlite:///./flota.db", "sqlite:///./flota.db"),
])
def test_normalizar_url(entrada, esperada):
    assert database.normalizar_url(entrada) == esperada


@pytest.mark.parametrize("retraso_s, penaliza", [(0, False), (170, False), (180, True)])
def test_penalizacion_trafico_por_retraso_tomtom(client, monkeypatch, retraso_s, penaliza):
    # 3 km en 30 min es lento (6 km/h), pero solo cuenta el retraso real: umbral del 10 %.
    monkeypatch.setenv("TOMTOM_API_KEY", "clave-test")
    monkeypatch.setattr(optimization.requests, "get", lambda *a, **k: _RespuestaTomTom(viaje_s=1800, retraso_s=retraso_s))
    _vehiculo(client, "V1", 10)
    _pedido(client, "P1", 4, 10.42)

    ruta = client.post("/api/optimizar", json={}).json()["rutas"][0]

    assert ("Tráfico" in ruta["factores_penalizacion"]) is penaliza


def test_penalizacion_trafico_sin_tomtom_usa_velocidad(client, monkeypatch):
    # Sin TomTom: 3 km en 3 min (60 km/h) no penaliza; a 10 km/h sí.
    _vehiculo(client, "V1", 10)
    _pedido(client, "P1", 4, 10.42)
    assert "Tráfico" not in client.post("/api/optimizar", json={}).json()["rutas"][0]["factores_penalizacion"]

    G = _grafo_lineal()
    for _, _, datos in G.edges(data=True):
        datos["travel_time"] = 360.0
    monkeypatch.setattr(optimization, "get_osm_graph", lambda: G)
    assert "Tráfico" in client.post("/api/optimizar", json={}).json()["rutas"][0]["factores_penalizacion"]


def test_grafo_de_cartagena_se_carga_sin_red(monkeypatch):
    def sin_red(*args, **kwargs):
        raise AssertionError("no debe descargar el grafo de OpenStreetMap")

    monkeypatch.setattr(optimization.ox, "graph_from_place", sin_red)
    monkeypatch.setattr(optimization, "G_OSM", None)

    G = optimization.get_osm_graph()

    assert len(G) > 10000
    _, _, datos = next(iter(G.edges(data=True)))
    assert isinstance(datos["length"], float)
    assert isinstance(datos["travel_time"], float)


def test_serializacion_del_grafo_conserva_el_ruteo():
    G = _grafo_lineal()

    copia = optimization.grafo_desde_dict(optimization.grafo_a_dict(G))

    assert sorted(copia.nodes(data=True)) == sorted(G.nodes(data=True))
    assert nx.shortest_path_length(copia, 0, 3, weight="length") == 3000.0
    assert nx.shortest_path_length(copia, 3, 0, weight="travel_time") == 180.0


def test_punto_junto_a_calle_sin_salida_se_enruta_por_la_red(client, monkeypatch):
    # El nodo 4 solo tiene entrada (0 -> 4): un vehículo pegado a él no podría salir.
    G = _grafo_lineal()
    G.add_node(4, y=10.389, x=-75.48)
    G.add_edge(0, 4, length=100.0, travel_time=6.0)
    monkeypatch.setattr(optimization, "cargar_grafo", lambda: G)
    monkeypatch.setattr(optimization, "G_OSM", None)
    monkeypatch.setattr(optimization, "get_osm_graph", ORIGINAL_GET_OSM_GRAPH)
    _vehiculo(client, "V1", 10, lat=10.389)
    _pedido(client, "P1", 4, 10.42)

    ruta = client.post("/api/optimizar", json={}).json()["rutas"][0]

    assert ruta["coordenadas"] == [[10.39, -75.48], [10.40, -75.48], [10.41, -75.48], [10.42, -75.48]]
    assert ruta["distancia"] == pytest.approx(3.0)


def _grafo_cuadricula(ancho, alto, paso_m=500.0):
    # Cuadrícula de calles de doble sentido; el nodo (x, y) está a ~550 m de sus vecinos.
    G = nx.MultiDiGraph(crs="epsg:4326")
    for x in range(ancho):
        for y in range(alto):
            G.add_node(x * 100 + y, y=10.40 + y * 0.005, x=-75.48 + x * 0.005)
    for x in range(ancho):
        for y in range(alto):
            for vx, vy in ((x + 1, y), (x, y + 1)):
                if vx < ancho and vy < alto:
                    u, v = x * 100 + y, vx * 100 + vy
                    G.add_edge(u, v, length=paso_m, travel_time=paso_m / 10)
                    G.add_edge(v, u, length=paso_m, travel_time=paso_m / 10)
    return G


def _pedido_en(client, pid, x, y):
    client.post("/api/pedidos", json={"id": pid, "demanda": 1, "latitud": 10.40 + y * 0.005, "longitud": -75.48 + x * 0.005})


def test_2opt_corrige_el_orden_del_vecino_mas_cercano(client, monkeypatch):
    # Vehículo en (1,1). Vecino más cercano: C, D, A, B = 1+1+2+5 = 9 cuadras.
    # Con 2-opt: A, D, C, B = 2+2+1+2 = 7 cuadras (el óptimo).
    monkeypatch.setattr(optimization, "get_osm_graph", lambda: _grafo_cuadricula(4, 3))
    client.post("/api/vehiculos", json={"id": "V1", "capacidad": 10, "latitud": 10.405, "longitud": -75.475})
    _pedido_en(client, "A", 0, 2)
    _pedido_en(client, "B", 3, 0)
    _pedido_en(client, "C", 1, 0)
    _pedido_en(client, "D", 0, 0)

    ruta = client.post("/api/optimizar", json={}).json()["rutas"][0]

    assert ruta["pedidos"] == ["A (1u)", "D (1u)", "C (1u)", "B (1u)"]
    assert ruta["distancia"] == pytest.approx(3.5)
    assert ruta["barrios"] == ["Barrio 10.41", "Barrio 10.4"]


def test_2opt_respeta_salida_fija_y_ruta_ya_optima():
    puntos = {0: 0, 1: 1, 2: 2, 3: 3}

    def dist(a, b):
        return abs(puntos[a] - puntos[b])

    assert optimization.mejorar_2opt([0, 1, 2, 3], dist) == [0, 1, 2, 3]
    assert optimization.mejorar_2opt([0, 3, 2, 1], dist) == [0, 1, 2, 3]
