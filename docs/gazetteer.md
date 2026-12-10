# Gazetteer

~~~sh
mapanchor gazetteer install --coverage europe-med
mapanchor gazetteer status
~~~

## Coverage

Coverage names can be combined with ISO alpha-2 country codes.

| Coverage | Included area |
|---|---|
| europe-med (default) | Europe and the Mediterranean coasts: 62 countries, longitude −32…60, latitude 27…72 |
| central-europe | AT, CZ, DE, HU, PL, SI, SK |
| europe, asia, africa | GeoNames continent membership |
| americas | GeoNames North and South America |
| oceania | GeoNames Oceania |
| world | All GeoNames country codes |
| ISO alpha-2 code | One country, e.g. CZ |

Examples: europe-med,EG or CZ,SK,AT. Continent and world selections need GeoNames country information; offline users can provide it with --from-dir.

## Commands

| Command | Effect |
|---|---|
| mapanchor gazetteer install --coverage COVERAGE | Install a preset or combined coverage |
| mapanchor gazetteer install --countries CODES | Install country codes; use either --coverage or --countries |
| --from-dir DIR | Use local GeoNames source files |
| --keep-sources | Retain source archives |
| mapanchor gazetteer update | Refresh the active coverage |
| mapanchor gazetteer status | Print active version, coverage, countries, date, size, places, aliases, and content hash; reports when no active gazetteer exists |
| mapanchor gazetteer rollback | Switch to the previous local version, if available |

Install and update show their progress through seven steps: download, reading places, and the index build, which is the longest part (about three minutes in total for europe-med). In a terminal this is one bar for the whole setup that updates in place, with the current step and the time left; when the output goes to a file or a pipe it is plain [i/total] lines per step.

The default writable data directory is ~/.local/share/mapanchor; set MAPANCHOR_DATA_DIR to move it. GeoNames requires CC BY 4.0 attribution to [GeoNames](https://www.geonames.org/).

Georeferencing first narrows the map to a region, then matches names there; a region hint skips the first step.
