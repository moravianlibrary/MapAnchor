from __future__ import annotations

import csv
import io
import json
import math
import re
from pathlib import Path
from xml.etree import ElementTree as ET

DEFAULT_CONFIDENCE = 0.9
MAX_GROUP_WORDS = 4
MAX_WORDS = 250000
POINT_HALF_SIZE = 4.0
INPUT_FORMATS = ("alto", "page", "json", "csv")
GROUP_MODES = ("line", "block", "none")
LABEL_EXTENSIONS = {".xml", ".json", ".csv", ".tsv"}


class LabelError(ValueError):
    pass


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(element, name):
    return [child for child in element if _local(child.tag) == name]


def _descendants(element, name):
    return [child for child in element.iter() if _local(child.tag) == name]


def _float(value, default=None):
    if value is None or str(value).strip() == "":
        return default
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError:
        return default
    return number if math.isfinite(number) else default


def _confidence(value):
    number = _float(value)
    if number is None:
        return DEFAULT_CONFIDENCE
    if number > 1.0:
        number /= 100.0
    return min(1.0, max(0.0, number))


def _points(value):
    numbers = [float(item) for item in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(value or ""))]
    return [[numbers[index], numbers[index + 1]] for index in range(0, len(numbers) - 1, 2)]


def _rectangle(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _box_polygon(element):
    x = _float(element.get("HPOS"))
    y = _float(element.get("VPOS"))
    width = _float(element.get("WIDTH"))
    height = _float(element.get("HEIGHT"))
    if None in (x, y, width, height) or width <= 0 or height <= 0:
        return None
    return _rectangle(x, y, x + width, y + height)


def _alto_polygon(element):
    for shape in _children(element, "Shape"):
        for polygon in _children(shape, "Polygon"):
            points = _points(polygon.get("POINTS"))
            if len(points) >= 3:
                return points
    return _box_polygon(element)


def _union_box(polygons):
    xs = [point[0] for polygon in polygons for point in polygon]
    ys = [point[1] for polygon in polygons for point in polygon]
    return _rectangle(min(xs), min(ys), max(xs), max(ys))


def _sheet(words, containers, size_wh, source_format, image_name, group_by):
    groups = []
    for members in containers:
        if group_by == "none" or not 2 <= len(members) <= MAX_GROUP_WORDS:
            continue
        group_index = len(groups)
        for member in members:
            member["group_id"] = group_index
        groups.append({"id": f"g{group_index + 1:05d}", "group_id": group_index,
                       "words": [member["id"] for member in members],
                       "text": " ".join(member["text"] for member in members),
                       "confidence": min(member["confidence"] for member in members),
                       "polygon": _union_box([member["polygon"] for member in members])})
    return {"image_name": image_name, "size_wh": size_wh, "source_format": source_format,
            "words": words, "groups": groups}


def _add_word(words, text, polygon, confidence):
    text = " ".join(str(text or "").split())
    if not text or polygon is None or len(polygon) < 3:
        return None
    if len(words) >= MAX_WORDS:
        raise LabelError(f"more than {MAX_WORDS} labels")
    word = {"id": f"w{len(words) + 1:05d}", "text": text,
            "polygon": [[float(x), float(y)] for x, y in polygon],
            "confidence": confidence, "group_id": None}
    words.append(word)
    return word


def read_alto(root, group_by="line"):
    pages = _descendants(root, "Page")
    if not pages:
        raise LabelError("ALTO file has no Page element")
    page = pages[0]
    unit = next((str(element.text or "").strip() for element in _descendants(root, "MeasurementUnit")), "pixel")
    width = _float(page.get("WIDTH"))
    height = _float(page.get("HEIGHT"))
    size_wh = [width, height] if width and height and width > 0 and height > 0 else None
    words = []
    containers = []
    blocks = _descendants(page, "TextBlock")
    for block in blocks:
        block_members = []
        for line in _descendants(block, "TextLine"):
            line_members = []
            strings = [string for string in _children(line, "String") if str(string.get("CONTENT") or "").strip()]
            located = [(string, _alto_polygon(string)) for string in strings]
            if strings and all(polygon is None for _, polygon in located):
                word = _add_word(words, " ".join(string.get("CONTENT") for string in strings),
                                 _alto_polygon(line), _confidence(strings[0].get("WC")))
                if word:
                    line_members.append(word)
            else:
                for string, polygon in located:
                    word = _add_word(words, string.get("CONTENT"), polygon, _confidence(string.get("WC")))
                    if word:
                        line_members.append(word)
            block_members.extend(line_members)
            if group_by == "line":
                containers.append(line_members)
        if group_by == "block":
            containers.append(block_members)
    file_names = _descendants(root, "fileName")
    image_name = str(file_names[0].text or "").strip() if file_names else None
    sheet = _sheet(words, containers, size_wh, "alto", image_name or None, group_by)
    sheet["units"] = unit or "pixel"
    return sheet


def _page_text(element):
    for equivalent in _children(element, "TextEquiv"):
        for unicode_element in _children(equivalent, "Unicode"):
            return str(unicode_element.text or ""), _confidence(equivalent.get("conf"))
    return "", DEFAULT_CONFIDENCE


def _page_polygon(element):
    for coords in _children(element, "Coords"):
        points = _points(coords.get("points"))
        if len(points) >= 3:
            return points
    return None


def read_page(root, group_by="line"):
    pages = _descendants(root, "Page")
    if not pages:
        raise LabelError("PAGE XML file has no Page element")
    page = pages[0]
    width = _float(page.get("imageWidth"))
    height = _float(page.get("imageHeight"))
    size_wh = [width, height] if width and height and width > 0 and height > 0 else None
    words = []
    containers = []
    for region in _descendants(page, "TextRegion"):
        region_members = []
        for line in _children(region, "TextLine"):
            line_members = []
            page_words = _children(line, "Word")
            if page_words:
                for page_word in page_words:
                    text, confidence = _page_text(page_word)
                    word = _add_word(words, text, _page_polygon(page_word), confidence)
                    if word:
                        line_members.append(word)
            else:
                text, confidence = _page_text(line)
                word = _add_word(words, text, _page_polygon(line), confidence)
                if word:
                    line_members.append(word)
            region_members.extend(line_members)
            if group_by == "line":
                containers.append(line_members)
        if group_by == "block":
            containers.append(region_members)
    return _sheet(words, containers, size_wh, "page", page.get("imageFilename") or None, group_by)


def _json_polygon(raw, index):
    polygon = raw.get("polygon")
    if isinstance(polygon, list) and polygon:
        try:
            points = [[float(point[0]), float(point[1])] for point in polygon]
        except (TypeError, ValueError, IndexError) as exc:
            raise LabelError(f"words[{index}].polygon must contain x,y coordinates") from exc
        if len(points) < 3:
            raise LabelError(f"words[{index}].polygon needs at least 3 points")
    else:
        box = raw.get("bbox")
        try:
            if isinstance(box, list) and len(box) == 4:
                x0, y0, x1, y1 = map(float, box)
                points = _rectangle(x0, y0, x1, y1)
            elif raw.get("x") is not None and raw.get("y") is not None:
                x, y = float(raw["x"]), float(raw["y"])
                points = _rectangle(x - POINT_HALF_SIZE, y - POINT_HALF_SIZE,
                                    x + POINT_HALF_SIZE, y + POINT_HALF_SIZE)
            else:
                raise LabelError(f"words[{index}] needs polygon, bbox or x and y")
        except (TypeError, ValueError) as exc:
            raise LabelError(f"words[{index}] has invalid coordinates") from exc
    if any(not math.isfinite(coordinate) for point in points for coordinate in point):
        raise LabelError(f"words[{index}] coordinates must be finite")
    return points


def read_json(value, group_by="line"):
    if isinstance(value, list):
        value = {"words": value}
    if not isinstance(value, dict):
        raise LabelError("JSON input must be an object or an array of labels")
    raw_words = value.get("words")
    if raw_words is None:
        raw_words = value.get("labels")
    if not isinstance(raw_words, list):
        raise LabelError("words must be an array")
    if len(raw_words) > MAX_WORDS:
        raise LabelError(f"more than {MAX_WORDS} labels")
    size = value.get("size_wh")
    if size is None and value.get("image_width") is not None:
        size = [value.get("image_width"), value.get("image_height")]
    size_wh = None
    if size is not None:
        try:
            size_wh = [float(size[0]), float(size[1])]
        except (TypeError, ValueError, IndexError) as exc:
            raise LabelError("size_wh must be [width, height]") from exc
        if size_wh[0] <= 0 or size_wh[1] <= 0:
            raise LabelError("image dimensions must be positive")
    words = []
    seen = set()
    for index, raw in enumerate(raw_words):
        if not isinstance(raw, dict) or not isinstance(raw.get("text"), str):
            raise LabelError(f"words[{index}] needs text")
        word_id = str(raw.get("id") or f"w{index + 1:05d}")
        if word_id in seen:
            raise LabelError(f"duplicate word id: {word_id}")
        seen.add(word_id)
        confidence = raw.get("confidence")
        if confidence is None:
            confidence = DEFAULT_CONFIDENCE
        else:
            try:
                confidence = float(confidence)
            except (TypeError, ValueError) as exc:
                raise LabelError(f"words[{index}].confidence must be a number") from exc
            if not 0.0 <= confidence <= 1.0:
                raise LabelError(f"words[{index}].confidence must be between 0 and 1")
        word = {"id": word_id, "text": " ".join(raw["text"].split()),
                "polygon": _json_polygon(raw, index), "confidence": confidence,
                "group_id": raw.get("group_id")}
        if raw.get("zone") in ("map", "frame", "margin", "unknown"):
            word["zone"] = raw["zone"]
        words.append(word)
    by_id = {word["id"]: word for word in words}
    groups = []
    raw_groups = value.get("groups") if group_by != "none" else None
    if isinstance(raw_groups, list):
        for index, raw in enumerate(raw_groups):
            if not isinstance(raw, dict):
                continue
            ids = [str(item) for item in raw.get("words") or [] if str(item) in by_id]
            if len(ids) < 2:
                continue
            members = [by_id[word_id] for word_id in ids]
            group = {"id": str(raw.get("id") or f"g{index + 1:05d}"), "group_id": raw.get("group_id", index),
                     "words": ids, "text": " ".join(member["text"] for member in members if member["text"]),
                     "confidence": min(member["confidence"] for member in members),
                     "polygon": raw.get("polygon") or _union_box([member["polygon"] for member in members])}
            if raw.get("zone") in ("map", "frame", "margin", "unknown"):
                group["zone"] = raw["zone"]
            groups.append(group)
    elif group_by != "none":
        by_group = {}
        for word in words:
            if word["group_id"] is not None:
                by_group.setdefault(str(word["group_id"]), []).append(word)
        for index, (group_id, members) in enumerate(sorted(by_group.items())):
            if not 2 <= len(members) <= MAX_GROUP_WORDS:
                continue
            groups.append({"id": f"g{index + 1:05d}", "group_id": group_id,
                           "words": [member["id"] for member in members],
                           "text": " ".join(member["text"] for member in members),
                           "confidence": min(member["confidence"] for member in members),
                           "polygon": _union_box([member["polygon"] for member in members])})
    sheet = {"image_name": value.get("image_name") or None, "size_wh": size_wh, "source_format": "json",
             "words": words, "groups": groups}
    if value.get("region"):
        sheet["region"] = value["region"]
    return sheet


def _column(row, *names):
    for name in names:
        if name in row and str(row[name]).strip() != "":
            return row[name]
    return None


def read_csv(text, group_by="line"):
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise LabelError("CSV input needs a header row")
    reader.fieldnames = [str(name or "").strip().casefold() for name in reader.fieldnames]
    if "text" not in reader.fieldnames:
        raise LabelError("CSV input needs a text column")
    words = []
    containers = {}
    for number, row in enumerate(reader, 2):
        x0 = _float(_column(row, "x0", "left", "xmin"))
        y0 = _float(_column(row, "y0", "top", "ymin"))
        x1 = _float(_column(row, "x1", "right", "xmax"))
        y1 = _float(_column(row, "y1", "bottom", "ymax"))
        x = _float(_column(row, "x"))
        y = _float(_column(row, "y"))
        width = _float(_column(row, "w", "width"))
        height = _float(_column(row, "h", "height"))
        if None not in (x0, y0, x1, y1):
            polygon = _rectangle(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        elif None not in (x, y, width, height):
            polygon = _rectangle(x, y, x + width, y + height)
        elif None not in (x, y):
            polygon = _rectangle(x - POINT_HALF_SIZE, y - POINT_HALF_SIZE,
                                 x + POINT_HALF_SIZE, y + POINT_HALF_SIZE)
        else:
            raise LabelError(f"CSV row {number} needs x,y or x0,y0,x1,y1 or x,y,width,height")
        word = _add_word(words, row.get("text"), polygon, _confidence(_column(row, "confidence", "conf")))
        group = _column(row, "group", "group_id", "line")
        if word and group is not None:
            containers.setdefault(str(group), []).append(word)
    return _sheet(words, list(containers.values()), None, "csv", None, group_by)


def detect_format(path, head):
    suffix = Path(path).suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".csv", ".tsv"):
        return "csv"
    stripped = head.lstrip("﻿ \t\r\n")
    if stripped.startswith("{") or stripped.startswith("["):
        return "json"
    if stripped.startswith("<"):
        if re.search(r"<(\w+:)?PcGts[\s>]", head):
            return "page"
        if re.search(r"<(\w+:)?alto[\s>]", head, re.IGNORECASE):
            return "alto"
        raise LabelError("XML input is neither ALTO nor PAGE XML")
    return "csv"


def parse_size(value):
    if value is None or str(value).strip() == "":
        return None
    match = re.fullmatch(r"\s*(\d+)\s*[xX×,]\s*(\d+)\s*", str(value))
    if not match or int(match.group(1)) < 1 or int(match.group(2)) < 1:
        raise LabelError("size must be WIDTHxHEIGHT in pixels, for example 9000x6500")
    return [int(match.group(1)), int(match.group(2))]


def read_text(text, input_format=None, group_by="line", name="labels"):
    if group_by not in GROUP_MODES:
        raise LabelError(f"group_by must be one of {', '.join(GROUP_MODES)}")
    selected = input_format or detect_format(name, text[:4096])
    if selected not in INPUT_FORMATS:
        raise LabelError(f"input format must be one of {', '.join(INPUT_FORMATS)}")
    if selected == "json":
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LabelError(f"invalid JSON: {exc.msg}") from exc
        return read_json(value, group_by)
    if selected == "csv":
        return read_csv(text, group_by)
    if "<!DOCTYPE" in text[:4096] or "<!ENTITY" in text[:4096]:
        raise LabelError("XML input must not declare a DOCTYPE or entities")
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as exc:
        raise LabelError(f"invalid XML: {exc}") from exc
    return read_alto(root, group_by) if selected == "alto" else read_page(root, group_by)


def read_labels(path, input_format=None, group_by="line"):
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LabelError(f"{path.name} is not UTF-8 text") from exc
    sheet = read_text(text, input_format, group_by, name=path.name)
    if not sheet.get("image_name"):
        sheet["image_name"] = path.name
    return sheet


def rescale(sheet, size_wh):
    current = sheet.get("size_wh")
    if size_wh is None:
        return sheet
    target = [int(size_wh[0]), int(size_wh[1])]
    if current is None:
        sheet["size_wh"] = target
        return sheet
    scale_x = target[0] / float(current[0])
    scale_y = target[1] / float(current[1])
    if abs(scale_x - 1.0) > 1e-6 or abs(scale_y - 1.0) > 1e-6:
        for item in sheet["words"] + sheet["groups"]:
            item["polygon"] = [[x * scale_x, y * scale_y] for x, y in item["polygon"]]
        sheet["input_scale"] = [round(scale_x, 6), round(scale_y, 6)]
    sheet["size_wh"] = target
    return sheet
