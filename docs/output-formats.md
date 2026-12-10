# Outputs

~~~sh
mapanchor map.alto.xml --format json,gcp,worldfile
~~~

## Formats

| Format | File | Output |
|---|---|---|
| json | .json | Full result: labels with coordinates, frame, fit and matches |
| geojson | .geojson | FeatureCollection of label coordinates, matched places and the map footprint; empty when the fit fails |
| gcp | .points | QGIS Georeferencer points file of the control points |
| worldfile | .wld | Six-line world file in EPSG:3857 |
| iiif | .georef.json | IIIF Georeference Annotation |
| csv | .csv | One row per label with pixel and geographic coordinates |

gcp, worldfile and iiif exist only for a successful fit: the CLI skips them, and the API answers 409.

GeoJSON coordinates are longitude, latitude. The points file uses #CRS: EPSG:4326 and columns mapX,mapY,sourceX,sourceY,enable; sourceY is negative image pixel y. The CSV columns are id, text, zone, x, y, lon, lat, place, geonames_id, control_point.

## World file

The world file is the best affine approximation of the fitted transform in Web Mercator (EPSG:3857), referenced to pixel centres. Rename it to match the image, for example map.jgw beside map.jpg, and set the layer CRS to EPSG:3857. For a small-scale map or a second-order fit, the points file or the IIIF annotation is more exact.

## IIIF Georeference Annotation

The annotation follows the [IIIF Georeference Extension](https://iiif.io/api/extension/georef/). Its target is the map frame when one was found, otherwise the whole image; its body holds the control points with resourceCoords and a polynomial transformation of the fitted order. Pass the IIIF image service or canvas URL with --iiif-source, or the annotation names the image file instead.

## JSON result fields

| Object | Fields |
|---|---|
| Result | schema_version, software, image_name, source_format, size_wh, region, counts, timings, words, groups, frame, georef; input_scale when labels were scaled; frame_ignored when a frame was found but left no label inside |
| counts | words, groups, words_in_map |
| timings | prepare_s, georef_s, total_s |
| Each word | id, text, polygon, confidence, group_id, zone, lon, lat |
| Each group | id, group_id, words, text, confidence, polygon, zone |
| georef | version, status, reason, summary, matches, word_matches, word_points, transform, gazetteer_id, search |
| georef.summary | words_considered, matches, inliers, rms_km, confidence, scale_m_per_px, scale_denominator_300dpi, footprint, center, area_label, coverage, transformation_order, threshold_m |

georef.status is found, not_found, or unavailable when no gazetteer is installed. Pixel coordinates use image pixels with the origin at upper left. The API JSON response also carries the GeoJSON under geojson.

Coordinates are approximate, typically about ±1–4 km, because historical labels are offset from the places they name.
