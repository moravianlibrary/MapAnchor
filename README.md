# MapAnchor

MapAnchor georeferences historical maps from their place-name labels. Give it the text and pixel positions of the labels on a map sheet, from any OCR engine or typed by hand, and it matches them against GeoNames and returns where the map lies: a pixel-to-coordinate transform, control points for QGIS, GeoJSON, a world file and a IIIF Georeference Annotation.

It contains no machine-learning models and does no OCR. Input is ALTO XML, PAGE XML, JSON or CSV.

## Docker quick start

~~~sh
docker compose up -d mapanchor
curl -F labels=@map.alto.xml -F image=@map.jpg http://localhost:8000/api/v1/georef
~~~

## Pip quick start

~~~sh
python3 -m venv .venv && source .venv/bin/activate
pip install .
mapanchor map.alto.xml --image map.jpg --format json,gcp,geojson
~~~

## Install

One line, no Python needed (installs [uv](https://docs.astral.sh/uv/) and the newest release):

~~~sh
curl -LsSf https://moravianlibrary.github.io/MapAnchor/install.sh | sh
~~~

On Windows:

~~~bat
powershell -ExecutionPolicy ByPass -c "irm https://moravianlibrary.github.io/MapAnchor/install.ps1 | iex"
~~~

## By hand, without any OCR

~~~sh
mapanchor app
~~~

A page opens in the browser: click about ten places on the scan, type their names, press Georeference, download the result.

See the [user guide](docs/index.md) for installation, inputs, outputs, the CLI and the API.

Code: Apache-2.0. GeoNames data: CC BY 4.0; attribute GeoNames.

## Acknowledgement

"The software was funded by the Institutional support for long term conceptual development of a research organization (The Moravian Library) by the Czech Ministry of Culture."