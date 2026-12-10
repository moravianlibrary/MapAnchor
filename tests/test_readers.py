import json

import pytest

from mapanchor import readers

ALTO = """<?xml version="1.0" encoding="UTF-8"?>
<alto xmlns="http://www.loc.gov/standards/alto/ns-v4#">
<Description><MeasurementUnit>pixel</MeasurementUnit>
<sourceImageInformation><fileName>map-1.jpg</fileName></sourceImageInformation></Description>
<Layout><Page ID="p" WIDTH="2000" HEIGHT="1000"><PrintSpace>
<TextBlock ID="b1">
<TextLine ID="l1"><String CONTENT="Nové" HPOS="100" VPOS="50" WIDTH="80" HEIGHT="20" WC="0.8"/><SP/>
<String CONTENT="Město" HPOS="190" VPOS="50" WIDTH="90" HEIGHT="20" WC="0.6"/></TextLine>
<TextLine ID="l2"><String CONTENT="Brünn" WC="0.95"><Shape><Polygon POINTS="10,10 60,12 59,30 9,28"/></Shape></String></TextLine>
<TextLine ID="l3"><String CONTENT="a" HPOS="1" VPOS="1" WIDTH="5" HEIGHT="5"/><String CONTENT="b" HPOS="7" VPOS="1" WIDTH="5" HEIGHT="5"/>
<String CONTENT="c" HPOS="13" VPOS="1" WIDTH="5" HEIGHT="5"/><String CONTENT="d" HPOS="19" VPOS="1" WIDTH="5" HEIGHT="5"/>
<String CONTENT="e" HPOS="25" VPOS="1" WIDTH="5" HEIGHT="5"/></TextLine>
<TextLine ID="l4" HPOS="500" VPOS="500" WIDTH="200" HEIGHT="30"><String CONTENT="Velká"/><String CONTENT="Bíteš"/></TextLine>
</TextBlock></PrintSpace></Page></Layout></alto>"""

PAGE = """<?xml version="1.0" encoding="UTF-8"?>
<PcGts xmlns="http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15">
<Page imageFilename="map-2.png" imageWidth="3000" imageHeight="2000">
<TextRegion id="r1"><Coords points="0,0 500,0 500,300 0,300"/>
<TextLine id="l1"><Coords points="10,10 200,10 200,40 10,40"/>
<Word id="w1"><Coords points="10,10 90,10 90,40 10,40"/><TextEquiv conf="0.7"><Unicode>Staré</Unicode></TextEquiv></Word>
<Word id="w2"><Coords points="100,10 200,10 200,40 100,40"/><TextEquiv><Unicode>Brno</Unicode></TextEquiv></Word>
<TextEquiv><Unicode>Staré Brno</Unicode></TextEquiv></TextLine>
<TextLine id="l2"><Coords points="10,100 200,100 200,140 10,140"/><TextEquiv conf="0.5"><Unicode>Olomouc</Unicode></TextEquiv></TextLine>
</TextRegion></Page></PcGts>"""


def test_alto_words_groups_shapes_and_line_fallback():
    sheet = readers.read_text(ALTO, name="x.xml")
    assert sheet["source_format"] == "alto"
    assert sheet["size_wh"] == [2000.0, 1000.0]
    assert sheet["image_name"] == "map-1.jpg"
    texts = [word["text"] for word in sheet["words"]]
    assert texts == ["Nové", "Město", "Brünn", "a", "b", "c", "d", "e", "Velká Bíteš"]
    assert sheet["words"][0]["polygon"] == [[100.0, 50.0], [180.0, 50.0], [180.0, 70.0], [100.0, 70.0]]
    assert sheet["words"][2]["polygon"][1] == [60.0, 12.0]
    assert sheet["words"][8]["polygon"][2] == [700.0, 530.0]
    assert [group["text"] for group in sheet["groups"]] == ["Nové Město"]
    assert sheet["groups"][0]["confidence"] == 0.6
    assert sheet["words"][0]["group_id"] == 0 and sheet["words"][3]["group_id"] is None
    assert readers.read_text(ALTO, group_by="none", name="x.xml")["groups"] == []


def test_page_words_and_line_level_text():
    sheet = readers.read_text(PAGE, name="x.xml")
    assert sheet["source_format"] == "page"
    assert sheet["size_wh"] == [3000.0, 2000.0]
    assert [word["text"] for word in sheet["words"]] == ["Staré", "Brno", "Olomouc"]
    assert sheet["words"][0]["confidence"] == 0.7
    assert sheet["words"][1]["confidence"] == readers.DEFAULT_CONFIDENCE
    assert sheet["groups"][0]["text"] == "Staré Brno"
    block = readers.read_text(PAGE, group_by="block", name="x.xml")
    assert block["groups"][0]["words"] == ["w00001", "w00002", "w00003"]


def test_json_accepts_polygon_bbox_point_and_groups():
    value = {"image_width": 1000, "image_height": 800, "region": "CZ", "words": [
        {"id": "a", "text": "Nová", "polygon": [[1, 1], [5, 1], [5, 4]], "confidence": 0.4},
        {"id": "b", "text": "Ves", "bbox": [6, 1, 10, 4]},
        {"text": "Brno", "x": 50, "y": 60}],
        "groups": [{"words": ["a", "b"]}, {"words": ["a"]}]}
    sheet = readers.read_text(json.dumps(value), name="labels.json")
    assert sheet["size_wh"] == [1000.0, 800.0]
    assert sheet["region"] == "CZ"
    assert sheet["words"][1]["polygon"] == [[6.0, 1.0], [10.0, 1.0], [10.0, 4.0], [6.0, 4.0]]
    assert sheet["words"][2]["id"] == "w00003"
    assert sheet["words"][2]["polygon"][0] == [46.0, 56.0]
    assert len(sheet["groups"]) == 1 and sheet["groups"][0]["text"] == "Nová Ves"
    assert readers.read_text(json.dumps(value["words"]), name="labels.json")["size_wh"] is None


@pytest.mark.parametrize("value", [
    {"words": "x"},
    {"words": [{"text": "a"}]},
    {"words": [{"text": "a", "polygon": [[1, 1], [2, 2]]}]},
    {"words": [{"text": "a", "bbox": [1, 2, 3, "x"]}]},
    {"words": [{"text": "a", "x": 1, "y": 2, "confidence": 3}]},
    {"words": [{"id": "a", "text": "a", "x": 1, "y": 2}, {"id": "a", "text": "b", "x": 1, "y": 2}]},
    {"size_wh": [0, 5], "words": []},
])
def test_json_rejects_malformed_labels(value):
    with pytest.raises(readers.LabelError):
        readers.read_text(json.dumps(value), name="labels.json")


def test_csv_points_boxes_groups_and_delimiters():
    sheet = readers.read_text("text;x;y;group\nNové;10;20;1\nMěsto;40;20;1\nBrno;100,5;200;\n", name="labels.csv")
    assert [word["text"] for word in sheet["words"]] == ["Nové", "Město", "Brno"]
    assert sheet["words"][2]["polygon"][0] == [96.5, 196.0]
    assert sheet["groups"][0]["text"] == "Nové Město"
    boxes = readers.read_text("Text,x0,y0,x1,y1,conf\nBrno,10,20,60,40,85\n", name="labels.csv")
    assert boxes["words"][0]["polygon"] == [[10.0, 20.0], [60.0, 20.0], [60.0, 40.0], [10.0, 40.0]]
    assert boxes["words"][0]["confidence"] == 0.85
    with pytest.raises(readers.LabelError):
        readers.read_text("text,foo\nBrno,1\n", name="labels.csv")
    with pytest.raises(readers.LabelError):
        readers.read_text("name,x,y\nBrno,1,2\n", name="labels.csv")


def test_format_detection_size_parsing_and_xml_safety():
    assert readers.detect_format("a.xml", "<?xml version='1.0'?><alto xmlns='x'>") == "alto"
    assert readers.detect_format("a.xml", "<pc:PcGts xmlns:pc='x'>") == "page"
    assert readers.detect_format("a.txt", ' [{"text": "a"}]') == "json"
    assert readers.detect_format("a.txt", "text,x,y") == "csv"
    with pytest.raises(readers.LabelError):
        readers.detect_format("a.xml", "<html>")
    assert readers.parse_size("9000x6500") == [9000, 6500]
    assert readers.parse_size(None) is None
    with pytest.raises(readers.LabelError):
        readers.parse_size("9000")
    with pytest.raises(readers.LabelError):
        readers.read_text('<!DOCTYPE alto [<!ENTITY a "b">]><alto/>', name="a.xml")
    with pytest.raises(readers.LabelError):
        readers.read_text("<alto><Layout>", input_format="alto")


def test_rescale_maps_label_units_to_image_pixels():
    sheet = readers.read_text(ALTO, name="x.xml")
    readers.rescale(sheet, [4000, 2000])
    assert sheet["size_wh"] == [4000, 2000]
    assert sheet["input_scale"] == [2.0, 2.0]
    assert sheet["words"][0]["polygon"][0] == [200.0, 100.0]
    assert sheet["groups"][0]["polygon"][0] == [200.0, 100.0]
    untouched = readers.read_text(PAGE, name="x.xml")
    readers.rescale(untouched, None)
    assert untouched["size_wh"] == [3000.0, 2000.0]
