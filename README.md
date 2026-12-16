# Vector Map Builder

A browser-based 3D high-definition (HD) vector map editor built on **Potree** and **Lanelet2**, designed for autonomous driving simulation, planning, and map annotation workflows.

## Key Capabilities

- **Project Workflow**: Manage map projects by status (`In Progress`, `Needs Changes`, `Completed`), bind point clouds, track review feedback, and launch directly into the 3D editor.
- **3D Point Cloud Visualization**: Potree LOD octree rendering with attribute/color mode switching, intensity range, point size, opacity, gamma, and ground filtering.
- **Point Cloud Conversion**: Upload `.pcd`, `.ply`, `.las`, or `.laz` files and convert them to Potree octree format (`PCD -> LAS -> Potree`).
- **Vector & HD Map Editing**:
  - **LineStrings**: Polyline, curve, and polygon drawing with 2D/3D view switching, snapping, vertex editing, boundary smoothing, and batch operations.
  - **Lanelets**: Assemble lanelets from left/right boundaries, configure direction/subtype, edit predecessor/successor topology, auto-connect, and generate centerlines or stop lines.
  - **Traffic & HD Features**: Directional markings, traffic lights, regulatory elements, road groups, junctions, crosswalks, speed limits, traffic signs, obstacles, and poles.
  - **Selection Commands**: Multi-selection geometric and topological commands (join, split, merge, straighten, width adjustment, line/polygon conversion).
- **Map Validation**: Topology checks (isolated, dangling, direction conflict, spatial gap) and geometry checks (self-intersection, overlap, boundary crossing).
- **Import & Export**: Import/export **Lanelet2 (`.osm`)** and **OpenDRIVE 1.7 (`.xodr`)** with UTM/MGRS projection support, preflight reports, and trajectory/metadata import.

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | Vue 3.5 + TypeScript + Vite + Element Plus + Potree + Three.js |
| Backend | Python 3.11+ + FastAPI + Pydantic + laspy (+ optional `lanelet2`) |
| Point Cloud Tools | `PotreeConverter` |
| Deployment | Docker + Docker Compose + Nginx |

## Repository Structure

```text
vector_map_builder/
├── frontend/               # Vue 3 + TypeScript + Potree web editor
│   ├── src/
│   │   ├── views/          # ProjectHome.vue (project hub), MapView.vue (3D editor)
│   │   ├── components/     # Toolbars, inspector panels, dialogs, file manager
│   │   ├── utils/          # DrawingManager, geometry, vertex editor, commands
│   │   └── api/            # Backend REST API client
│   ├── Dockerfile
│   └── nginx.conf
├── backend/                # FastAPI backend & map/pointcloud services
│   ├── app/
│   │   ├── main.py         # FastAPI routes
│   │   ├── config.py       # Environment settings
│   │   ├── projects.py     # Project & feedback management
│   │   ├── lanelet2_service.py
│   │   ├── converters/     # PCD/LAS -> Potree conversion pipeline
│   │   └── ...             # Export/import (Lanelet2, OpenDRIVE), commands, HD features
│   ├── tests/              # Pytest test suite
│   └── Dockerfile
├── scripts/                # Setup, deployment, and point cloud conversion scripts
│   ├── start.sh            # Docker Compose lifecycle helper
│   ├── deploy.sh           # One-click host + Docker setup
│   ├── build_potreeconverter.sh
│   ├── convert_pointcloud.sh
│   ├── convert_debug.sh
│   ├── fix_libtbb.sh
│   ├── fix-daemon.json
│   └── pcd2las.py
├── data/                   # Runtime data directory (ignored by git)
└── docker-compose.yml
```

## Quick Start

### Option 1: Docker Compose

```bash
./scripts/start.sh          # Build images and start services
# Frontend: http://localhost
# Backend:  http://localhost:8000/api/health
```

### Option 2: Local Development

**1. Start Backend (`http://localhost:8000`)**

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

DATA_DIR=../data \
POINTCLOUD_DIR=../data/pointclouds \
RAW_DIR=../data/raw \
MAP_FILE=../data/map.json \
EXPORTS_DIR=../data/exports \
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

**2. Start Frontend (`http://localhost:5173`)**

```bash
cd frontend
npm install
npm run dev
```

> **Note**: On filesystems that do not support POSIX symlinks (e.g. exFAT), install with `npm install --no-bin-links` and start with `node ./node_modules/vite/bin/vite.js`.

## Testing & Verification

```bash
# Backend tests
cd backend && pytest

# Frontend typecheck & production build
cd frontend
npx vue-tsc --noEmit
npm run build
```

## License

Apache-2.0
