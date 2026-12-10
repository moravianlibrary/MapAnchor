import json
import zipfile

import pytest

from mapanchor import gazetteer

WIDTH, HEIGHT = 8000, 6000
PLACES = [("Kostelany", 700, 500), ("Vranovice", 2600, 700), ("Hlubocany", 5200, 600), ("Zdislavice", 7400, 800),
          ("Bohuslavice", 900, 2500), ("Radostice", 3300, 2900), ("Milonice", 5800, 2600),
          ("Drahotin", 7300, 3100), ("Svatoborice", 800, 5200), ("Lhotany", 3000, 5400),
          ("Petrovany", 5500, 5100), ("Jaromerice", 7500, 5500), ("Tesetice", 4100, 1500),
          ("Otaslavice", 1900, 4000)]


def lonlat(x, y):
    return 16.0 + x * 0.0001, 49.6 - y * 0.00007


def _row(place_id, name, latitude, longitude):
    fields = [str(place_id), name, name, "", f"{latitude:.6f}", f"{longitude:.6f}", "P", "PPL", "CZ",
              "", "", "", "", "", "1000", "0", "", "", ""]
    return "\t".join(fields) + "\n"


def box(x, y, half_width=60, half_height=15):
    return [x - half_width, y - half_height, x + half_width, y + half_height]


@pytest.fixture()
def tiny_gazetteer(tmp_path, monkeypatch):
    source = tmp_path / "geonames"
    source.mkdir()
    rows = ""
    for index, (name, x, y) in enumerate(PLACES, 1):
        lon, lat = lonlat(x, y)
        rows += _row(index, name, lat, lon)
    with zipfile.ZipFile(source / "CZ.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("CZ.txt", rows)
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "false")
    monkeypatch.delenv("MAPANCHOR_BUILTIN_GAZETTEER_DIR", raising=False)
    return gazetteer.install_gazetteer("CZ", from_dir=source)


@pytest.fixture()
def labels_json(tmp_path):
    words = []
    for name, x, y in PLACES:
        words.append({"text": name, "bbox": box(x, y)})
    words.append({"text": "Legenda", "bbox": box(400, 5900)})
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps({"size_wh": [WIDTH, HEIGHT], "words": words}), encoding="utf-8")
    return path


@pytest.fixture()
def labels_alto(tmp_path):
    lines = []
    for index, (name, x, y) in enumerate(PLACES):
        x0, y0, x1, y1 = box(x, y)
        lines.append(f'<TextBlock ID="b{index}"><TextLine ID="l{index}" HPOS="{x0}" VPOS="{y0}" '
                     f'WIDTH="{x1 - x0}" HEIGHT="{y1 - y0}"><String CONTENT="{name}" HPOS="{x0}" VPOS="{y0}" '
                     f'WIDTH="{x1 - x0}" HEIGHT="{y1 - y0}" WC="0.91"/></TextLine></TextBlock>')
    text = ('<?xml version="1.0" encoding="UTF-8"?><alto xmlns="http://www.loc.gov/standards/alto/ns-v4#">'
            '<Description><MeasurementUnit>pixel</MeasurementUnit><sourceImageInformation>'
            '<fileName>sheet.jpg</fileName></sourceImageInformation></Description><Layout>'
            f'<Page ID="p1" WIDTH="{WIDTH}" HEIGHT="{HEIGHT}"><PrintSpace>{"".join(lines)}</PrintSpace></Page>'
            '</Layout></alto>')
    path = tmp_path / "sheet.alto.xml"
    path.write_text(text, encoding="utf-8")
    return path
