import json

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from conftest import HEIGHT, PLACES, WIDTH


@pytest.fixture()
def client(tiny_gazetteer, tmp_path):
    with TestClient(create_app({"data_dir": str(tmp_path / "data")})) as test_client:
        yield test_client


def test_health_and_gazetteer_summary(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    summary = client.get("/api/v1/gazetteer").json()
    assert summary["gazetteer"]["coverage"] == "CZ"
    assert summary["gazetteer"]["places"] == len(PLACES)
    assert "{z}" in summary["tiles"]["url"] and summary["tiles"]["attribution"]


def test_json_body_returns_result_and_geojson(client, labels_json):
    response = client.post("/api/v1/georef", content=labels_json.read_bytes(),
                           headers={"content-type": "application/json"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["georef"]["status"] == "found"
    assert body["size_wh"] == [WIDTH, HEIGHT]
    assert body["geojson"]["type"] == "FeatureCollection"
    assert body["image_name"] == "labels.json"


def test_multipart_upload_with_formats_and_options(client, labels_alto):
    def post(fmt, **fields):
        return client.post(f"/api/v1/georef?fmt={fmt}", data=fields,
                           files={"labels": ("sheet.alto.xml", labels_alto.read_bytes(), "application/xml")})

    points = post("gcp", region="CZ")
    assert points.status_code == 200 and points.text.startswith("#CRS: EPSG:4326")
    assert len(post("worldfile").text.splitlines()) == 6
    annotation = post("iiif", iiif_source="https://example.org/iiif/x").json()
    assert annotation["target"]["source"]["id"] == "https://example.org/iiif/x"
    assert post("csv").headers["content-type"].startswith("text/csv")
    assert post("geojson").headers["content-type"].startswith("application/geo+json")
    scaled = post("json", size="800x600").json()
    assert scaled["size_wh"] == [800, 600] and scaled["input_scale"] == [0.1, 0.1]


def test_request_errors(client, labels_json):
    headers = {"content-type": "application/json"}
    assert client.post("/api/v1/georef", content=b"{", headers=headers).status_code == 400
    assert client.post("/api/v1/georef?fmt=pdf", content=labels_json.read_bytes(), headers=headers).status_code == 400
    assert client.post("/api/v1/georef?region=US", content=labels_json.read_bytes(),
                       headers=headers).status_code == 400
    assert client.post("/api/v1/georef", content=json.dumps({"words": []}), headers=headers).status_code == 400
    assert client.post("/api/v1/georef", data={"region": "CZ"}, files={"other": ("a.txt", b"x")}).status_code == 400
    few = json.dumps({"size_wh": [1000, 800], "words": [{"text": "Kostelany", "x": 5, "y": 5}]})
    assert client.post("/api/v1/georef", content=few, headers=headers).json()["georef"]["status"] == "not_found"
    assert client.post("/api/v1/georef?fmt=gcp", content=few, headers=headers).status_code == 409
    assert client.post("/api/v1/georef", data={"frame": "maybe"},
                       files={"labels": ("a.json", labels_json.read_bytes())}).status_code == 400
    assert client.post("/api/v1/georef", files={"labels": ("a.json", labels_json.read_bytes()),
                                                "image": ("a.png", b"not an image")}).status_code == 400


def test_api_key_upload_limit_and_busy_workers(tiny_gazetteer, tmp_path, labels_json):
    headers = {"content-type": "application/json"}
    app = create_app({"data_dir": str(tmp_path / "data"), "api_key": "secret", "workers": 1})
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/v1/gazetteer").status_code == 401
        assert client.post("/api/v1/georef", content=labels_json.read_bytes(), headers=headers).status_code == 401
        headers["X-API-Key"] = "secret"
        assert client.post("/api/v1/georef", content=labels_json.read_bytes(), headers=headers).status_code == 200
        app.state.slots.acquire()
        busy = client.post("/api/v1/georef", content=labels_json.read_bytes(), headers=headers)
        assert busy.status_code == 503 and busy.headers["retry-after"] == "5"
        app.state.slots.release()
    small = create_app({"data_dir": str(tmp_path / "data"), "max_upload_bytes": 10})
    with TestClient(small) as client:
        big = b"x" * (2 << 20)
        assert client.post("/api/v1/georef", content=big, headers={"content-type": "application/json"}).status_code == 413


def test_web_page_and_label_parsing(client, labels_alto):
    page = client.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "api/v1/georef" in page.text and "<title>MapAnchor</title>" in page.text
    parsed = client.post("/api/v1/labels", content=labels_alto.read_bytes(), headers={"content-type": "text/plain"})
    assert parsed.status_code == 200
    body = parsed.json()
    assert body["source_format"] == "alto" and body["size_wh"] == [WIDTH, HEIGHT]
    assert len(body["words"]) == len(PLACES) and body["words"][0]["text"] == "Kostelany"
    assert client.post("/api/v1/labels", content=b"<html/>", headers={"content-type": "text/plain"}).status_code == 400


def test_typed_points_as_the_web_page_sends_them(client):
    words = [{"id": f"m{index}", "text": name, "x": x, "y": y, "confidence": 1}
             for index, (name, x, y) in enumerate(PLACES[:9], 1)]
    words.append({"id": "m99", "text": "Nowhereville", "x": 4000, "y": 3000, "confidence": 1})
    payload = json.dumps({"image_name": "scan.jpg", "size_wh": [WIDTH, HEIGHT], "words": words})
    response = client.post("/api/v1/georef?fmt=json&group_by=none&region=CZ", content=payload,
                           headers={"content-type": "application/json"})
    body = response.json()
    assert body["georef"]["status"] == "found", body["georef"].get("reason")
    assert body["georef"]["summary"]["inliers"] == 9
    assert body["georef"]["word_matches"]["m1"]["inlier"] is True
    assert "m99" not in body["georef"]["word_matches"]
    assert body["image_name"] == "scan.jpg"
