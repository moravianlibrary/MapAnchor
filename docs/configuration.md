# Configuration

~~~sh
export MAPANCHOR_DATA_DIR=/srv/mapanchor
uvicorn api.app:app --host 0.0.0.0 --port 8000
~~~

| Variable | Default | Effect |
|---|---:|---|
| MAPANCHOR_DATA_DIR | ~/.local/share/mapanchor | Writable gazetteer directory |
| MAPANCHOR_BUILTIN_GAZETTEER_DIR | unset | Read-only gazetteer fallback |
| MAPANCHOR_GEONAMES_URL | https://download.geonames.org/export/dump/ | Download base URL; Docker build argument too |
| MAPANCHOR_GAZETTEER_AUTO_INSTALL | true | Install europe-med on first georeference |
| MAPANCHOR_MAX_IMAGE_PIXELS | 400000000 | Largest image, in pixels, accepted by the CLI and API |
| MAPANCHOR_MAX_UPLOAD_BYTES | 157286400 (150 MiB) | API request byte limit |
| MAPANCHOR_WORKERS | 2 | Maps georeferenced at the same time by the API; further requests get 503 |
| MAPANCHOR_API_KEY | unset | Shared X-API-Key secret |
| MAPANCHOR_TILE_URL | https://tile.openstreetmap.org/{z}/{x}/{y}.png | Background map tiles of the web page, with {z}, {x}, {y}; empty turns the background map off |
| MAPANCHOR_TILE_ATTRIBUTION | © OpenStreetMap contributors | Credit shown on the background map |

Docker build arguments are MAPANCHOR_COVERAGE (default europe-med) and MAPANCHOR_GEONAMES_URL. See [Docker](docker.md), [API](api.md), and [gazetteer](gazetteer.md).
