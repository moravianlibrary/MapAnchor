# MapAnchor

MapAnchor places a historical map on real-world coordinates using only the place names written on it. It takes label text with pixel positions, from any OCR engine or typed by hand, and matches the names against GeoNames.

It does no OCR and contains no machine-learning models.

## Quick start

~~~sh
docker compose up -d mapanchor
curl -F labels=@map.alto.xml -F image=@map.jpg http://localhost:8000/api/v1/georef
~~~

or without Docker:

~~~sh
pip install .
mapanchor map.alto.xml --image map.jpg --format json,gcp,geojson
~~~

or with no label file at all, [by hand](app.md): click about ten places on the scan and type their names.

~~~sh
curl -LsSf https://moravianlibrary.github.io/MapAnchor/install.sh | sh
mapanchor app
~~~

Docker images work fully offline. A pip install downloads place-name data the first time it georeferences a map; see [Install](install.md).

## What goes in and what comes out

| In | Out |
|---|---|
| Labels as [ALTO, PAGE XML, JSON or CSV](input-formats.md) | Pixel-to-coordinate transform and fit quality (JSON) |
| Optionally the map image, to find the map frame | Control points for the QGIS Georeferencer |
| Optionally a region hint | GeoJSON, world file, IIIF Georeference Annotation, CSV of label coordinates |

## Next

- [By hand](app.md) in the browser, or the [CLI](cli.md) and [HTTP API](api.md) for label files, [Docker](docker.md) to run a service.
- [Inputs](input-formats.md) and [outputs](output-formats.md).
- [Gazetteer](gazetteer.md) to choose coverage (Europe, world, …), [configuration](configuration.md).
- [How it works](method.md), [FAQ](troubleshooting.md).
