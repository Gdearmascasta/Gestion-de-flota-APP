"""Descarga la red vial de Cartagena desde OpenStreetMap y la guarda en data/.

Uso (desde backend/): python scripts/generar_grafo.py
"""
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from optimization import RUTA_GRAFO, descargar_grafo, grafo_a_dict  # noqa: E402


def main():
    G = descargar_grafo()
    with gzip.open(RUTA_GRAFO, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(grafo_a_dict(G), f, separators=(",", ":"))
    print(f"{RUTA_GRAFO}: {len(G)} nodos, {G.number_of_edges()} aristas")


if __name__ == "__main__":
    main()
