from __future__ import annotations

import csv
import io
import json
import math

import numpy as np

from . import georef
from .gazetteer import EARTH_RADIUS_M

OUTPUT_EXTENSIONS = {"json": ".json", "geojson": ".geojson", "gcp": ".points", "worldfile": ".wld",
                     "iiif": ".georef.json", "csv": ".csv"}
CONTENT_TYPES = {"json": "application/json", "geojson": "application/geo+json", "gcp": "text/plain; charset=utf-8",
                 "worldfile": "text/plain; charset=utf-8", "iiif": "application/json",
                 "csv": "text/csv; charset=utf-8"}
WORLD_FILE_CRS = "EPSG:3857"
IIIF_CONTEXT = ["http://iiif.io/api/extension/georef/1/context.json",
                "http://iiif.io/api/presentation/3/context.json"]


class NotGeoreferenced(ValueError):
    pass


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite coordinate")
    text = f"{number:.8f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _found(result):
    block = result.get("georef") or {}
    if block.get("status") != "found" or not block.get("transform"):
        raise NotGeoreferenced(block.get("reason") or "the map was not georeferenced")
    return block


def control_points(result):
    block = result.get("georef") or {}
    if block.get("status") != "found":
        return []
    return [match for match in block.get("matches") or []
            if match.get("inlier") and match.get("lon") is not None and match.get("lat") is not None]


def geojson(result):
    block = result.get("georef") or {}
    name = str(result.get("image_name") or "map")
    return georef.geojson(block, map_id=name.rsplit(".", 1)[0] or name)


def gcp_points(result):
    _found(result)
    rows = ["#CRS: EPSG:4326", "mapX,mapY,sourceX,sourceY,enable"]
    for match in control_points(result):
        rows.append(",".join((_number(match["lon"]), _number(match["lat"]),
                              _number(match["x"]), _number(-float(match["y"])), "1")))
    return "\n".join(rows) + "\n"


def _web_mercator(lon, lat):
    lat = min(85.05112878, max(-85.05112878, float(lat)))
    return (EARTH_RADIUS_M * math.radians(float(lon)),
            EARTH_RADIUS_M * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def world_file_parameters(result, samples=9):
    block = _found(result)
    width, height = result["size_wh"]
    pixels = []
    targets = []
    for row in np.linspace(0.0, float(height), samples):
        for column in np.linspace(0.0, float(width), samples):
            point = georef.pixel_to_geo(block, float(column), float(row))
            if point is None or not all(math.isfinite(value) for value in point):
                continue
            pixels.append([float(column), float(row), 1.0])
            targets.append(_web_mercator(point[0], point[1]))
    if len(pixels) < 3:
        raise NotGeoreferenced("the transform cannot be expressed as a world file")
    solution, *_ = np.linalg.lstsq(np.asarray(pixels), np.asarray(targets), rcond=None)
    a, d = float(solution[0][0]), float(solution[0][1])
    b, e = float(solution[1][0]), float(solution[1][1])
    c = float(solution[2][0]) + 0.5 * a + 0.5 * b
    f = float(solution[2][1]) + 0.5 * d + 0.5 * e
    return [a, d, b, e, c, f]


def world_file(result):
    return "\n".join(f"{value:.10f}" for value in world_file_parameters(result)) + "\n"


def _mask_polygon(result):
    width, height = result["size_wh"]
    frame = result.get("frame") or {}
    polygon = frame.get("polygon") if frame.get("status") not in (None, "none") else None
    if polygon and len(polygon) >= 3 and not result.get("frame_ignored"):
        return [[float(x), float(y)] for x, y in polygon]
    return [[0.0, 0.0], [float(width), 0.0], [float(width), float(height)], [0.0, float(height)]]


def iiif_annotation(result, source=None, source_type="ImageService2"):
    block = _found(result)
    width, height = result["size_wh"]
    points = " ".join(f"{_number(round(x, 1))},{_number(round(y, 1))}" for x, y in _mask_polygon(result))
    order = int((block.get("summary") or {}).get("transformation_order") or 1)
    features = [{"type": "Feature",
                 "properties": {"resourceCoords": [round(float(match["x"]), 1), round(float(match["y"]), 1)],
                                "text": match.get("text"), "place": match.get("name"),
                                "geonames_id": match.get("geonames_id")},
                 "geometry": {"type": "Point", "coordinates": [float(match["lon"]), float(match["lat"])]}}
                for match in control_points(result)]
    return {"@context": IIIF_CONTEXT, "type": "Annotation", "motivation": "georeferencing",
            "target": {"type": "SpecificResource",
                       "source": {"id": source or str(result.get("image_name") or "map"), "type": source_type,
                                  "width": int(width), "height": int(height)},
                       "selector": {"type": "SvgSelector",
                                    "value": f'<svg width="{int(width)}" height="{int(height)}">'
                                             f'<polygon points="{points}" /></svg>'}},
            "body": {"type": "FeatureCollection",
                     "transformation": {"type": "polynomial", "options": {"order": order}},
                     "features": features}}


def labels_csv(result):
    matches = (result.get("georef") or {}).get("word_matches") or {}
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", "text", "zone", "x", "y", "lon", "lat", "place", "geonames_id", "control_point"])
    for word in result.get("words") or []:
        x, y = georef._polygon_centroid(word.get("polygon") or [])
        match = matches.get(word["id"]) or {}
        inlier = bool(match.get("inlier"))
        writer.writerow([word["id"], word.get("text", ""), word.get("zone", ""), _number(round(float(x), 1)),
                         _number(round(float(y), 1)),
                         "" if word.get("lon") is None else _number(word["lon"]),
                         "" if word.get("lat") is None else _number(word["lat"]),
                         match.get("name") or "" if inlier else "",
                         match.get("geonames_id") or "" if inlier else "", "1" if inlier else "0"])
    return output.getvalue()


def render(result, selected_format, iiif_source=None):
    if selected_format == "json":
        return json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if selected_format == "geojson":
        return json.dumps(geojson(result), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if selected_format == "gcp":
        return gcp_points(result)
    if selected_format == "worldfile":
        return world_file(result)
    if selected_format == "iiif":
        return json.dumps(iiif_annotation(result, source=iiif_source), ensure_ascii=False, indent=2,
                          allow_nan=False) + "\n"
    if selected_format == "csv":
        return labels_csv(result)
    raise ValueError(f"unknown output format: {selected_format}")
