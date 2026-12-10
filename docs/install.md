# Install

~~~sh
curl -LsSf https://moravianlibrary.github.io/MapAnchor/install.sh | sh
~~~

On Windows:

~~~bat
powershell -ExecutionPolicy ByPass -c "irm https://moravianlibrary.github.io/MapAnchor/install.ps1 | iex"
~~~

One line, no Python needed. It installs [uv](https://docs.astral.sh/uv/) if it is missing, then the newest MapAnchor release with a supported Python and the packages for the [by-hand page](app.md), and puts mapanchor on your PATH. Open a new terminal afterwards and type mapanchor app.

If uv is already on your PATH, the script uses it instead of installing another copy. Rerunning the line upgrades to the newest release; set MAPANCHOR_VERSION=v0.1.0 first to install a specific tag. The scripts ([install.sh](install.sh), [install.ps1](install.ps1)) only wrap uv; by hand:

~~~sh
uv tool install --force --python 3.13 "mapanchor[api] @ https://github.com/moravianlibrary/MapAnchor/archive/refs/tags/v0.1.0.zip"
~~~

Keep --python: uv otherwise picks the newest Python, which may not be supported.

## Install from a checkout

~~~sh
python3 -m venv .venv
source .venv/bin/activate
pip install .
mapanchor --help
~~~

MapAnchor requires Python 3.10 or newer. The command-line tool needs numpy, rapidfuzz, OpenCV, shapely and Pillow. The HTTP API needs the extra packages:

~~~sh
pip install ".[api]"
~~~

## Where is GeoNames data?

| Install | GeoNames availability |
|---|---|
| Docker image (europe-med or world) | Data is built in; georeferencing works fully offline. |
| One-line installer or pip install | The first georeference downloads europe-med (about 117 MB; a few minutes to build). Offline machines can use **mapanchor gazetteer install --from-dir DIR**. |

For an offline gazetteer install, provide GeoNames files in a local directory:

~~~sh
mapanchor gazetteer install --coverage europe-med --from-dir /path/to/geonames
~~~

Then georeference a map with the [CLI](cli.md), or start the [HTTP API](api.md). See [gazetteer options](gazetteer.md) and [configuration](configuration.md).

## Uninstalling

~~~sh
uv tool uninstall mapanchor    # installed with the one-line installer or uv
pip uninstall mapanchor        # installed with pip, inside its virtual environment
~~~

Downloaded place names live in ~/.local/share/mapanchor (or MAPANCHOR_DATA_DIR) and are not removed.
