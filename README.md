# Gestión de Flotas y Optimización de Rutas

Aplicación full-stack para gestionar vehículos y pedidos logísticos, con cálculo automático y optimización de rutas de entrega usando el algoritmo de Vecino Más Cercano (Nearest Neighbor) sobre la red vial de Cartagena de OpenStreetMap.

## Características

- **Gestión de Flota:** Crea, edita y elimina vehículos con capacidades específicas.
- **Gestión de Pedidos:** Registra ubicaciones de entrega y su demanda.
- **Optimización de Rutas:** Algoritmo heurístico que asigna pedidos a vehículos respetando la capacidad y minimizando la distancia por calle (OpenStreetMap vía OSMnx, sin servicios externos). Después, una mejora 2-opt reordena las paradas de cada ruta (en pruebas con 25 pedidos en Cartagena recorta entre un 5 y un 9 % de distancia).
- **Tráfico en vivo (opcional):** Con una clave de TomTom, los tiempos de cada ruta se recalculan con el tráfico actual y el mapa muestra capas de tráfico e incidentes que se refrescan cada 2 minutos.
- **Datos persistentes:** Vehículos y pedidos se guardan en PostgreSQL (o SQLite en local), así que sobreviven a los reinicios del servidor.
- **Visualización en Mapa:** Integración con Leaflet para ver ubicaciones y rutas trazadas.

## Estructura del Proyecto

- `/backend`: API construida con Python y FastAPI.
- `/frontend`: Aplicación SPA construida con React y Vite.

## Ejecución Local

### Prerrequisitos

- Python 3.9+
- Node.js 18+

### Backend

1. Abre una terminal en la carpeta `backend/`.
2. Opcional: crea un entorno virtual (`python -m venv venv` y actívalo).
3. Instala dependencias: `pip install -r requirements.txt`.
4. Opcional: copia `.env.example` a `.env`. Sin `DATABASE_URL` se usa un SQLite local (`backend/flota.db`); con `TOMTOM_API_KEY` los tiempos se calculan con tráfico en vivo.
5. Ejecuta el servidor: `python main.py` o `uvicorn main:app --reload`.
6. La API estará disponible en `http://localhost:8000`. Puedes ver la documentación en `/docs`.

La primera optimización descarga el grafo vial de Cartagena desde OpenStreetMap y lo guarda en `backend/cache/`, así que tarda más que las siguientes.

#### Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

### Frontend

1. Abre una terminal en la carpeta `frontend/`.
2. Instala dependencias: `npm install`.
3. Ejecuta en modo desarrollo: `npm run dev`.
4. Abre `http://localhost:5173` en tu navegador.

## Despliegue

- **Backend (Render):** define `DATABASE_URL` con la cadena de conexión de tu PostgreSQL (Neon, Supabase o Render; sirve tal cual la copias) y, opcionalmente, `TOMTOM_API_KEY`. Las tablas se crean solas al arrancar. Sin `DATABASE_URL`, los datos van a un SQLite que Render borra en cada reinicio. El archivo `.env` no se sube al repositorio.
- **Frontend (Vercel):** define `VITE_API_URL` con la URL pública del backend terminada en `/api` (ver `frontend/.env.example`). Sin ella, el frontend no puede contactar con la API. Opcionalmente define `VITE_TOMTOM_KEY` para la capa de tráfico; esa clave queda visible en el navegador, así que restríngela a tu dominio en el panel de TomTom.


