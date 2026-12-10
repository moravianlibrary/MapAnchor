import json

import numpy as np
import pytest
from PIL import Image

from conftest import HEIGHT, PLACES, WIDTH, lonlat
from mapanchor import core, georef, readers, writers


def test_end_to_end_from_json_and_alto(tiny_gazetteer, labels_json, labels_alto):
    for path in (labels_json, labels_alto):
        result = core.georeference_file(path)
        block = result["georef"]
        assert block["status"] == "found", block.get("reason")
        assert block["summary"]["inliers"] == len(PLACES)
        assert result["software"].startswith("mapanchor-")
        assert result["size_wh"] == [WIDTH, HEIGHT]
        assert result["counts"]["words_in_map"] == result["counts"]["words"]
        lon, lat = georef.pixel_to_geo(block, 4000, 3000)
        expected = lonlat(4000, 3000)
        assert abs(lon - expected[0]) < 0.005 and abs(lat - expected[1]) < 0.005
        first = result["words"][0]
        assert abs(first["lon"] - lonlat(700, 500)[0]) < 0.005
        json.dumps(result, allow_nan=False)


def test_writers_produce_consistent_outputs(tiny_gazetteer, labels_json):
    result = core.georeference_file(labels_json)
    points = writers.gcp_points(result).splitlines()
    assert points[:2] == ["#CRS: EPSG:4326", "mapX,mapY,sourceX,sourceY,enable"]
    assert len(points) == 2 + len(PLACES)
    assert any(line.endswith(",700,-500,1") for line in points)
    collection = writers.geojson(result)
    kinds = [feature["properties"]["kind"] for feature in collection["features"]]
    assert kinds.count("word") == len(PLACES) + 1 and kinds.count("footprint") == 1
    a, d, b, e, c, f = writers.world_file_parameters(result)
    assert a > 0 and e < 0 and abs(b) < abs(a) * 0.01 and abs(d) < abs(e) * 0.01
    x, y = 5200.0, 600.0
    east, north = writers._web_mercator(*lonlat(x, y))
    assert abs(a * (x - 0.5) + b * (y - 0.5) + c - east) < 400
    assert abs(d * (x - 0.5) + e * (y - 0.5) + f - north) < 400
    assert len(writers.world_file(result).splitlines()) == 6
    annotation = writers.iiif_annotation(result, source="https://example.org/iiif/map")
    assert annotation["motivation"] == "georeferencing"
    assert annotation["target"]["source"] == {"id": "https://example.org/iiif/map", "type": "ImageService2",
                                              "width": WIDTH, "height": HEIGHT}
    assert annotation["target"]["selector"]["value"].startswith(f'<svg width="{WIDTH}" height="{HEIGHT}"><polygon')
    order = result["georef"]["summary"]["transformation_order"]
    assert order in (1, 2)
    assert annotation["body"]["transformation"] == {"type": "polynomial", "options": {"order": order}}
    assert len(annotation["body"]["features"]) == len(PLACES)
    assert annotation["body"]["features"][0]["properties"]["resourceCoords"] == [700.0, 500.0]
    rows = writers.labels_csv(result).splitlines()
    assert rows[0] == "id,text,zone,x,y,lon,lat,place,geonames_id,control_point"
    assert rows[1].startswith("w00001,Kostelany,map,700,500,") and rows[1].endswith(",Kostelany,1,1")
    assert rows[-1].startswith("w00015,Legenda,map,") and rows[-1].endswith(",,,0")
    for name in writers.OUTPUT_EXTENSIONS:
        assert writers.render(result, name)


def test_failed_fit_blocks_transform_outputs_only(tiny_gazetteer, tmp_path):
    path = tmp_path / "few.json"
    path.write_text(json.dumps({"size_wh": [1000, 800], "words": [
        {"text": "Kostelany", "x": 100, "y": 100}, {"text": "Vranovice", "x": 800, "y": 600}]}), encoding="utf-8")
    result = core.georeference_file(path)
    assert result["georef"]["status"] == "not_found"
    assert result["words"][0]["lon"] is None
    for name in ("gcp", "worldfile", "iiif"):
        with pytest.raises(writers.NotGeoreferenced):
            writers.render(result, name)
    assert writers.geojson(result)["features"] == []
    assert writers.labels_csv(result).splitlines()[1].endswith(",,,,,0")


def test_missing_gazetteer_is_reported_not_raised(tmp_path, monkeypatch, labels_json):
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "false")
    monkeypatch.delenv("MAPANCHOR_BUILTIN_GAZETTEER_DIR", raising=False)
    result = core.georeference_file(labels_json)
    assert result["georef"]["status"] == "unavailable"
    assert "mapanchor gazetteer install" in result["georef"]["reason"]


def test_size_rules_and_scaling_to_image(tiny_gazetteer, tmp_path, labels_alto):
    image_path = tmp_path / "half.png"
    Image.fromarray(np.full((HEIGHT // 20, WIDTH // 20, 3), 235, dtype=np.uint8)).save(image_path)
    result = core.georeference_file(labels_alto, image_path=image_path, use_frame=False)
    assert result["size_wh"] == [WIDTH // 20, HEIGHT // 20]
    assert result["input_scale"] == [0.05, 0.05]
    assert result["image_name"] == "half.png"
    assert result["georef"]["status"] == "found"
    assert abs(result["georef"]["summary"]["scale_m_per_px"] / 20 - 7.5) < 1.0
    no_size = tmp_path / "nosize.csv"
    no_size.write_text("text,x,y\nKostelany,700,500\n", encoding="utf-8")
    with pytest.raises(readers.LabelError):
        core.georeference_file(no_size)
    assert core.georeference_file(no_size, size_wh=[WIDTH, HEIGHT])["size_wh"] == [WIDTH, HEIGHT]
    millimetres = tmp_path / "mm.alto.xml"
    millimetres.write_text(labels_alto.read_text(encoding="utf-8").replace("pixel", "mm10"), encoding="utf-8")
    with pytest.raises(readers.LabelError):
        core.georeference_file(millimetres)
    with pytest.raises(core.ImageError):
        core.georeference_file(labels_alto, image_path=tmp_path / "missing.png")


def test_frame_zones_exclude_margin_labels(tiny_gazetteer, tmp_path, labels_json):
    import cv2

    scale = 0.25
    canvas = np.full((int(HEIGHT * scale), int(WIDTH * scale), 3), 236, dtype=np.uint8)
    cv2.rectangle(canvas, (int(200 * scale), int(200 * scale)), (int(7800 * scale), int(5750 * scale)), (20, 20, 20), 3)
    image_path = tmp_path / "sheet.png"
    cv2.imwrite(str(image_path), canvas)
    result = core.georeference_file(labels_json, image_path=image_path)
    frame = result["frame"]
    assert result["size_wh"] == [int(WIDTH * scale), int(HEIGHT * scale)]
    assert frame["status"] in ("found", "partial")
    zones = {word["text"]: word["zone"] for word in result["words"]}
    assert zones["Kostelany"] == "map"
    assert zones["Legenda"] != "map"
    assert result["counts"]["words_in_map"] == len(PLACES)
    assert result["georef"]["status"] == "found"
