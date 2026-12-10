# By hand

~~~sh
curl -LsSf https://moravianlibrary.github.io/MapAnchor/install.sh | sh
mapanchor app
~~~

The app opens a page in your browser where you point at places on the scan and type their names. About ten places are enough for most sheets.

## Steps

1. **Open map image.** Choose a JPEG or PNG scan, or drop it on the page. The image stays in your browser; only the names and their positions are sent to MapAnchor.
2. **Click a town and type its name** as it is written on the map, then press Enter. Click the town symbol, or the middle of the name if there is none. Historical spellings such as Brünn or Olmütz are fine.
3. Repeat, **spread over the sheet**: near the corners and edges matters more than many names in one area.
4. **From six places on, the map is located as you go.** Every added, moved, renamed, or deleted place recalculates the result, which takes about a second. The panel shows where the map lies, how many of your places agree, the typical error in kilometres, and a fit grade with advice on what to add.
5. **See it on a real map.** A small map in the corner shows the scan laid over a present-day map. Click it to enlarge; there you can zoom, move, and change the scan opacity to compare roads and rivers. Back to the scan, or Esc, returns to the places.
6. **Download** QGIS points, GeoJSON, a world file, an IIIF annotation, CSV, or the full JSON; see [outputs](output-formats.md).

## Live result

| Shown | Meaning |
|---|---|
| n of 6 places needed | Fewer than six names; nothing is calculated yet |
| Fit: Weak | The places used sit close together, covering under 15 % of the sheet |
| Fit: Just enough | Fewer than eight places agree |
| Fit: Good | At least eight places agree and cover at least 15 % of the sheet |
| Fit: Strong | At least twelve places agree and cover at least 30 % of the sheet |
| Not located yet | The names do not agree on one place; add more, check spellings, or limit the countries |

Live updates stop above 60 places; press Georeference to recalculate then. Untick "Update as I add places" to calculate only when you press Georeference. Pressing the button also opens the large map.

## Working with places

| Action | How |
|---|---|
| Zoom and move | Scroll to zoom, drag the map to move, Fit to see the whole sheet |
| Rename or delete a place | Click its marker or its row in the list |
| Move a place | Drag its marker |
| Start from OCR output | Import labels loads an ALTO, PAGE XML, JSON, or CSV file as markers to correct; see [inputs](input-formats.md) |
| Keep your work | Places are remembered in the browser per image; Save labels downloads them as JSON, which the [CLI](cli.md) also accepts |
| Narrow the search | Under Options, "Search only in these countries" takes two-letter codes such as CZ,AT. Empty means all installed countries. Use it when you know where the map is and few places are entered |

After georeferencing, a green marker is a control point, with the GeoNames place it matched. A red marker was not used: the name was not found, or its position disagrees with the others. Check its spelling and position, or delete it.

## Options

| Option | Default | Use |
|---|---|---|
| --port N | 8000 | Port of the local page |
| --host ADDRESS | 127.0.0.1 | Address to listen on; the default is reachable only from this computer |
| --no-browser | off | Do not open a browser window |

The one-line installer is described in [Install](install.md). The first start downloads the place names (about 117 MB) before the page opens. The same page is served at / by the [HTTP API](api.md) and the [Docker](docker.md) image. The background map is the only thing the page loads from outside: its tiles come from OpenStreetMap, straight to your browser. Set MAPANCHOR_TILE_URL to use another tile server, or to an empty value for no background map; see [configuration](configuration.md). TIFF and JPEG 2000 scans must be converted to JPEG or PNG first, because browsers cannot display them.
