from __future__ import annotations

import math
import os
import time
from pathlib import Path

from . import __version__, frame, georef, readers

SCHEMA_VERSION = "1.0"
FRAME_MAX_PIXELS = 64_000_000
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".jp2")


class ImageError(ValueError):
    pass


def max_image_pixels():
    return int(os.environ.get("MAPANCHOR_MAX_IMAGE_PIXELS", "400000000"))


def image_size(path):
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    try:
        with Image.open(path) as image:
            width, height = image.size
    except Exception as exc:
        raise ImageError(f"could not read image: {Path(path).name}") from exc
    if width < 1 or height < 1:
        raise ImageError(f"image has invalid dimensions: {Path(path).name}")
    if width * height > max_image_pixels():
        raise ImageError(f"image has {width * height} pixels; limit is {max_image_pixels()}")
    return [int(width), int(height)]


def _load_for_frame(path):
    import cv2
    import numpy as np

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        from PIL import Image

        Image.MAX_IMAGE_PIXELS = None
        try:
            with Image.open(path) as source:
                image = cv2.cvtColor(np.asarray(source.convert("RGB")), cv2.COLOR_RGB2BGR)
        except Exception as exc:
            raise ImageError(f"could not decode image: {Path(path).name}") from exc
    height, width = image.shape[:2]
    if width * height > FRAME_MAX_PIXELS:
        scale = math.sqrt(FRAME_MAX_PIXELS / (width * height))
        image = cv2.resize(image, (max(1, int(width * scale)), max(1, int(height * scale))),
                           interpolation=cv2.INTER_AREA)
    return image


def _scale_polygon(polygon, scale_x, scale_y):
    return [[round(float(x) * scale_x, 1), round(float(y) * scale_y, 1)] for x, y in polygon]


def _scale_frame(frame_result, scale_x, scale_y):
    for key in ("polygon", "outer_polygon", "paper_polygon"):
        if frame_result.get(key):
            frame_result[key] = _scale_polygon(frame_result[key], scale_x, scale_y)
    for panel in frame_result.get("panels") or []:
        for key in ("polygon", "outer_polygon"):
            if panel.get(key):
                panel[key] = _scale_polygon(panel[key], scale_x, scale_y)


def _detect_frame(sheet, image_path):
    image = _load_for_frame(image_path)
    width, height = sheet["size_wh"]
    scale_x = image.shape[1] / width
    scale_y = image.shape[0] / height
    polygons = [_scale_polygon(word["polygon"], scale_x, scale_y) for word in sheet["words"]]
    found = frame.detect_frame(image, polygons)
    _scale_frame(found, 1.0 / scale_x, 1.0 / scale_y)
    return found


def _default_zones(sheet):
    for item in sheet["words"] + sheet["groups"]:
        item.setdefault("zone", "map")


def prepare(sheet, image_path=None, size_wh=None, use_frame=True):
    if not isinstance(sheet.get("words"), list):
        raise readers.LabelError("label input has no words")
    sheet.setdefault("groups", [])
    target = size_wh
    if image_path is not None:
        measured = image_size(image_path)
        if target is None:
            target = measured
    units = str(sheet.get("units") or "pixel").casefold()
    if units not in ("pixel", "pixels", "px") and target is None:
        raise readers.LabelError(f"label coordinates are in {sheet.get('units')}; give the image or its pixel size")
    readers.rescale(sheet, target)
    if not sheet.get("size_wh"):
        raise readers.LabelError("image size is unknown; give the image or its pixel size")
    sheet["size_wh"] = [int(round(sheet["size_wh"][0])), int(round(sheet["size_wh"][1]))]
    if sheet["size_wh"][0] * sheet["size_wh"][1] > max_image_pixels():
        raise ImageError(f"image size exceeds {max_image_pixels()} pixels")
    sheet["frame"] = None
    if image_path is not None and use_frame and sheet["words"]:
        found = _detect_frame(sheet, image_path)
        sheet["frame"] = found
        if found.get("status") not in (None, "none") and found.get("polygon"):
            frame.apply_zones(sheet, found)
            if not any(word["zone"] == "map" for word in sheet["words"]):
                for item in sheet["words"] + sheet["groups"]:
                    item["zone"] = "map"
                sheet["frame_ignored"] = True
    _default_zones(sheet)
    return sheet


def run(sheet, image_path=None, size_wh=None, region=None, use_frame=True, gazetteer=None, progress=None):
    started = time.perf_counter()
    timings = {}
    prepare(sheet, image_path=image_path, size_wh=size_wh, use_frame=use_frame)
    timings["prepare_s"] = round(time.perf_counter() - started, 2)
    stage_started = time.perf_counter()
    selected_region = region if region is not None else sheet.get("region")
    block = georef.georeference(sheet, gazetteer=gazetteer, progress=progress, region=selected_region)
    timings["georef_s"] = round(time.perf_counter() - stage_started, 2)
    for word in sheet["words"]:
        word.setdefault("lon", None)
        word.setdefault("lat", None)
    timings["total_s"] = round(time.perf_counter() - started, 2)
    zones = [word.get("zone", "map") for word in sheet["words"]]
    result = {"schema_version": SCHEMA_VERSION, "software": f"mapanchor-{__version__}",
              "image_name": sheet.get("image_name"), "source_format": sheet.get("source_format"),
              "size_wh": sheet["size_wh"], "region": selected_region,
              "counts": {"words": len(sheet["words"]), "groups": len(sheet["groups"]),
                         "words_in_map": zones.count("map")},
              "timings": timings, "words": sheet["words"], "groups": sheet["groups"],
              "frame": sheet.get("frame"), "georef": block}
    if sheet.get("input_scale"):
        result["input_scale"] = sheet["input_scale"]
    if sheet.get("frame_ignored"):
        result["frame_ignored"] = True
    return result


def georeference_file(labels_path, image_path=None, size_wh=None, region=None, input_format=None,
                      group_by="line", use_frame=True, gazetteer=None, progress=None):
    sheet = readers.read_labels(labels_path, input_format=input_format, group_by=group_by)
    if image_path is not None:
        sheet["image_name"] = Path(image_path).name
    return run(sheet, image_path=image_path, size_wh=size_wh, region=region, use_frame=use_frame,
               gazetteer=gazetteer, progress=progress)
