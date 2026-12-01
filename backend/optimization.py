import gzip
import json
import math
import os
from functools import lru_cache
from pathlib import Path

import requests
import osmnx as ox
import networkx as nx
from fastapi import HTTPException
from models import Vehiculo, Pedido, RutaVehiculo, OptimizacionResponse, ConfiguracionRuta

G_OSM = None
LUGAR_OSM = "Cartagena, Colombia"
# Descargar el grafo desde Overpass tarda varios minutos y cargarlo en GraphML supera
# los 512 MB de Render; se versiona solo lo que usa el ruteo (regenerar con
# python scripts/generar_grafo.py).
RUTA_GRAFO = Path(__file__).resolve().parent / "data" / "cartagena_drive.json.gz"


def descargar_grafo():
    G = ox.graph_from_place(LUGAR_OSM, network_type="drive")
    G = ox.add_edge_speeds(G)
    return ox.add_edge_travel_times(G)


def grafo_a_dict(G):
    return {
        "crs": str(G.graph["crs"]),
        "nodos": [[n, d["x"], d["y"]] for n, d in G.nodes(data=True)],
        "aristas": [[u, v, k, d["length"], d["travel_time"]] for u, v, k, d in G.edges(keys=True, data=True)],
    }


def grafo_desde_dict(datos):
    G = nx.MultiDiGraph(crs=datos["crs"])
    G.add_nodes_from((n, {"x": x, "y": y}) for n, x, y in datos["nodos"])
    G.add_edges_from((u, v, k, {"length": largo, "travel_time": tiempo}) for u, v, k, largo, tiempo in datos["aristas"])
    return G


def cargar_grafo():
    if RUTA_GRAFO.exists():
        print(f"Cargando grafo de OSM desde {RUTA_GRAFO.name}...")
        with gzip.open(RUTA_GRAFO, "rt", encoding="utf-8") as f:
            return grafo_desde_dict(json.load(f))
    print(f"Descargando grafo de OSM para {LUGAR_OSM} (puede tardar varios minutos)...")
    return descargar_grafo()


def get_osm_graph():
    global G_OSM
    if G_OSM is None:
        G = cargar_grafo()
        # Calles sin salida o de un solo sentido sin retorno dejan nodos desde los que no hay
        # camino al resto; los puntos solo se ajustan a la red donde todo es alcanzable.
        conectada = max(nx.strongly_connected_components(G), key=len)
        G_OSM = G.subgraph(conectada).copy()
    return G_OSM

def obtener_barrio_nominatim(lat, lon):
    try:
        url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lon}&format=json"
        headers = {'User-Agent': 'GestionDeFlotas/1.0'}
        r = requests.get(url, headers=headers, timeout=2)
        if r.status_code == 200:
            data = r.json()
            address = data.get('address', {})
            barrio = address.get('neighbourhood') or address.get('suburb') or address.get('city_district') or "Desconocido"
            return barrio
    except (requests.RequestException, ValueError):
        pass
    return "Desconocido"

TOMTOM_ROUTING_URL = "https://api.tomtom.com/routing/1/calculateRoute/{}/json"
TOMTOM_MAX_PUNTOS = 152  # origen + destino + 150 paradas intermedias
UMBRAL_RETRASO_TRAFICO = 0.10  # fracción del tiempo de viaje perdida por tráfico que activa la penalización


def tiempo_con_trafico_tomtom(coordenadas):
    """Minutos de viaje y de retraso con el tráfico actual, o None si TomTom no está disponible."""
    clave = os.environ.get("TOMTOM_API_KEY")
    if not clave or not 2 <= len(coordenadas) <= TOMTOM_MAX_PUNTOS:
        return None
    ubicaciones = ":".join(f"{lat},{lon}" for lat, lon in coordenadas)
    params = {"key": clave, "traffic": "true", "travelMode": "car", "routeType": "fastest"}
    try:
        r = requests.get(TOMTOM_ROUTING_URL.format(ubicaciones), params=params, timeout=5)
        if r.status_code != 200:
            print(f"TomTom respondió {r.status_code}; se usan los tiempos de OSM")
            return None
        resumen = r.json()["routes"][0]["summary"]
        return resumen["travelTimeInSeconds"] / 60.0, resumen.get("trafficDelayInSeconds", 0) / 60.0
    except (requests.RequestException, ValueError, KeyError, IndexError) as e:
        print(f"Error consultando TomTom: {e.__class__.__name__}; se usan los tiempos de OSM")
        return None


def mejorar_2opt(ruta, dist):
    """Invierte tramos de la ruta mientras acorte la distancia total; ruta[0] no se mueve.

    Las distancias por calle son asimétricas (sentidos de vía), así que cada candidato
    se evalúa completo en vez de con la fórmula de delta del 2-opt simétrico.
    """
    def costo(r):
        return sum(dist(r[i], r[i + 1]) for i in range(len(r) - 1))

    mejor, mejor_costo = list(ruta), costo(ruta)
    mejorado = True
    while mejorado:
        mejorado = False
        for i in range(1, len(mejor) - 1):
            for j in range(i + 1, len(mejor)):
                candidata = mejor[:i] + mejor[i:j + 1][::-1] + mejor[j + 1:]
                c = costo(candidata)
                if c < mejor_costo - 1e-6:
                    mejor, mejor_costo, mejorado = candidata, c, True
    return mejor


def optimizar_rutas(vehiculos: list[Vehiculo], pedidos: list[Pedido], config: ConfiguracionRuta) -> OptimizacionResponse:
    G = get_osm_graph()

    # Construir lista de todos los puntos y su nodo más cercano en la red vial
    puntos = [(v.latitud, v.longitud) for v in vehiculos] + [(p.latitud, p.longitud) for p in pedidos]
    nodos_puntos = list(ox.distance.nearest_nodes(G, [lon for _, lon in puntos], [lat for lat, _ in puntos]))

    # Matriz de distancias por calle (metros) sobre el grafo de OpenStreetMap
    distancias_calle = []
    for nodo in nodos_puntos:
        largos = nx.single_source_dijkstra_path_length(G, nodo, weight="length")
        distancias_calle.append([largos.get(destino) for destino in nodos_puntos])

    # Función auxiliar para distancia; sin camino en el grafo se usa la distancia euclidiana
    def get_dist(idx1, idx2):
        dist = distancias_calle[idx1][idx2] or 0.0

        if dist == 0.0 and idx1 != idx2:
            lat1, lon1 = puntos[idx1]
            lat2, lon2 = puntos[idx2]
            dx = lat1 - lat2
            dy = (lon1 - lon2) * math.cos(math.radians((lat1 + lat2) / 2))
            dist = math.sqrt(dx*dx + dy*dy) * 111000.0 # meters

        return dist

    rutas = []
    pedidos_pendientes = list(range(len(vehiculos), len(puntos))) # indices en la matriz
    demandas_pendientes = {i: pedidos[i - len(vehiculos)].demanda for i in pedidos_pendientes}
    
    distancia_total = 0.0
    tiempo_total = 0.0
    vehiculos_usados = 0
    combustible_total = 0.0
    
    for v_idx, v in enumerate(vehiculos):
        if not pedidos_pendientes:
            break
            
        ruta_puntos_indices = [v_idx]
        pedidos_ruta = []
        barrios_ruta = []
        capacidad_restante = v.capacidad
        carga_actual = 0
        pos_actual_idx = v_idx
        
        while pedidos_pendientes and capacidad_restante > 0:
            mejor_pedido_idx = None
            mejor_distancia = float('inf')
            mejor_lista_idx = -1
            
            for i, p_idx in enumerate(pedidos_pendientes):
                if demandas_pendientes[p_idx] > 0:
                    dist = get_dist(pos_actual_idx, p_idx)
                    if dist < mejor_distancia:
                        mejor_distancia = dist
                        mejor_pedido_idx = p_idx
                        mejor_lista_idx = i
            
            if mejor_pedido_idx is not None:
                p = pedidos[mejor_pedido_idx - len(vehiculos)]
                
                demanda_actual = demandas_pendientes[mejor_pedido_idx]
                cantidad_a_llevar = min(demanda_actual, capacidad_restante)
                
                pedidos_ruta.append(f"{p.id} ({cantidad_a_llevar}u)")
                ruta_puntos_indices.append(mejor_pedido_idx)
                
                capacidad_restante -= cantidad_a_llevar
                carga_actual += cantidad_a_llevar
                demandas_pendientes[mejor_pedido_idx] -= cantidad_a_llevar
                
                barrio = obtener_barrio_nominatim(p.latitud, p.longitud)
                barrios_ruta.append(barrio)
                
                pos_actual_idx = mejor_pedido_idx
                
                if demandas_pendientes[mejor_pedido_idx] == 0:
                    pedidos_pendientes.pop(mejor_lista_idx)
            else:
                break
                
        if pedidos_ruta:
            # 2-opt sobre las paradas: la salida (el vehículo) queda fija y el final es libre
            paradas = list(zip(ruta_puntos_indices[1:], pedidos_ruta, barrios_ruta))
            orden = mejorar_2opt(ruta_puntos_indices, get_dist)
            por_punto = {idx: (etiqueta, barrio) for idx, etiqueta, barrio in paradas}
            ruta_puntos_indices = orden
            pedidos_ruta = [por_punto[idx][0] for idx in orden[1:]]
            barrios_ruta = [por_punto[idx][1] for idx in orden[1:]]

            # Generar geometría usando OSMnx
            ruta_coordenadas = []
            dist_ruta = 0.0
            tiempo_ruta = 0.0
            nodes = [nodos_puntos[idx] for idx in ruta_puntos_indices]
                
            full_route = []
            for i in range(len(nodes)-1):
                try:
                    segment = nx.shortest_path(G, nodes[i], nodes[i+1], weight="length")
                    full_route += segment
                    dist_ruta += nx.shortest_path_length(G, nodes[i], nodes[i+1], weight="length") / 1000.0 # km
                    try:
                        tiempo_ruta += nx.shortest_path_length(G, nodes[i], nodes[i+1], weight="travel_time") / 60.0 # min
                    except (KeyError, nx.NetworkXException):
                        dist = nx.shortest_path_length(G, nodes[i], nodes[i+1], weight="length") / 1000.0
                        tiempo_ruta += (dist / 40.0) * 60.0
                except nx.NetworkXNoPath:
                    print(f"No path found between {nodes[i]} and {nodes[i+1]}")
                    
            if full_route:
                # Convertir a [lat, lon] para Leaflet
                ruta_coordenadas = [[G.nodes[n]['y'], G.nodes[n]['x']] for n in full_route]
            else:
                # Fallback final a líneas rectas
                ruta_coordenadas = [[puntos[idx][0], puntos[idx][1]] for idx in ruta_puntos_indices]
                dist_ruta = sum(get_dist(ruta_puntos_indices[i], ruta_puntos_indices[i+1]) for i in range(len(ruta_puntos_indices)-1)) / 1000.0
                tiempo_ruta = (dist_ruta / 40.0) * 60.0

            fuente_tiempo = "osm"
            retraso_trafico = 0.0
            trafico = tiempo_con_trafico_tomtom([puntos[idx] for idx in ruta_puntos_indices])
            if trafico:
                tiempo_ruta, retraso_trafico = trafico
                fuente_tiempo = "tomtom"

            barrios_unicos = []
            for b in barrios_ruta:
                if b not in barrios_unicos and b != "Desconocido":
                    barrios_unicos.append(b)

            # Calcular combustible basado en modelo hiperrealista
            factor_carga = (carga_actual / v.capacidad) * config.penalizacion_carga if v.capacidad > 0 else 0.0
            
            if fuente_tiempo == "tomtom":
                hay_trafico = tiempo_ruta > 0 and retraso_trafico / tiempo_ruta >= UMBRAL_RETRASO_TRAFICO
            else:
                # Sin datos en vivo, una velocidad media baja es la única señal de congestión.
                velocidad_promedio = dist_ruta / (tiempo_ruta / 60) if tiempo_ruta > 0 else 0.0
                hay_trafico = velocidad_promedio < 30.0 and dist_ruta > 0
            factor_trafico = config.penalizacion_trafico if hay_trafico else 0.0
            
            nodos_por_km = len(full_route) / dist_ruta if dist_ruta > 0 else 0.0
            factor_semaforos = config.penalizacion_semaforos if nodos_por_km > 15.0 else 0.0
            
            ajuste_total = 1.0 + factor_carga + factor_trafico + factor_semaforos
            rendimiento_real = config.base_km_galon / ajuste_total
            
            consumo = dist_ruta / rendimiento_real if rendimiento_real > 0 else 0.0
            eficiencia = (dist_ruta / consumo) if consumo > 0 else 0.0
            
            factores_aplicados = []
            if factor_carga > 0: factores_aplicados.append("Carga")
            if factor_trafico > 0: factores_aplicados.append("Tráfico")
            if factor_semaforos > 0: factores_aplicados.append("Semáforos")

            rutas.append(RutaVehiculo(
                vehiculo_id=v.id,
                pedidos=pedidos_ruta,
                coordenadas=ruta_coordenadas,
                distancia=dist_ruta,
                tiempo_ruta=tiempo_ruta,
                carga_total=carga_actual,
                barrios=barrios_unicos,
                combustible_consumido=consumo,
                eficiencia=eficiencia,
                factores_penalizacion=factores_aplicados,
                retraso_trafico_min=retraso_trafico,
                fuente_tiempo=fuente_tiempo
            ))
            distancia_total += dist_ruta
            tiempo_total += tiempo_ruta
            vehiculos_usados += 1
            combustible_total += consumo

    if pedidos_pendientes:
        raise HTTPException(
            status_code=400, 
            detail="La flota disponible no tiene capacidad suficiente para cumplir de forma obligatoria con la demanda de todos los pedidos."
        )

    eficiencia_promedio = (distancia_total / combustible_total) if combustible_total > 0 else 0.0
    tiempo_promedio_vehiculo = (tiempo_total / vehiculos_usados) if vehiculos_usados > 0 else 0.0

    return OptimizacionResponse(
        rutas=rutas,
        distancia_total=distancia_total,
        tiempo_estimado=tiempo_total,
        vehiculos_usados=vehiculos_usados,
        combustible_total=combustible_total,
        eficiencia_promedio=eficiencia_promedio,
        tiempo_promedio_vehiculo=tiempo_promedio_vehiculo
    )
