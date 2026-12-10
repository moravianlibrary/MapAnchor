import math

import numpy as np

from mapanchor import georef


class FixtureGazetteer:
    def __init__(self, names):
        self.names = names
        self.keys = {key: name for name in names for key in georef.normalize_forms(name)}

    def exact_aliases(self, forms):
        found = []
        for form in forms:
            name = self.keys.get(form)
            if name is None:
                continue
            x, y, lon, lat = self.names[name]
            found.append({"id": name, "name": name, "alias": name, "matched_key": form,
                          "lat": lat, "lon": lon, "feature_class": "P", "feature_code": "PPL",
                          "population": 1000, "weight": 1.0})
        return found

    def fuzzy_keys(self, forms, limit=700):
        return []

    def places_for_keys(self, keys):
        return []


def test_inlier_threshold_scales_with_map_resolution():
    width, height = 7000, 5461
    small_scale = np.asarray([[0.0, 0.0], [width * 254.0, 0.0],
                              [0.0, -height * 254.0]])
    large_scale = np.asarray([[0.0, 0.0], [10000.0, 0.0], [0.0, -8000.0]])
    capped = np.asarray([[0.0, 0.0], [width * 500.0, 0.0],
                         [0.0, -height * 500.0]])
    assert georef._inlier_threshold(small_scale, width, height) == 10160.0
    assert georef._inlier_threshold(large_scale, 1000, 800) == 1500.0
    assert georef._inlier_threshold(capped, width, height) == 15000.0


def test_country_filter_is_omitted_when_a_proposal_has_multiple_meaningful_countries():
    box = [-20.0, 40.0, 20.0, 70.0]
    scores = [("GB", 40.0), ("DE", 20.0), ("NL", 15.0),
              ("FR", 10.0), ("IE", 15.0)]
    observations = [{"candidates": [{"country": country, "lon": 0.0,
                                      "lat": 50.0, "score": score}]}
                    for country, score in scores]
    assert georef._proposal_country_filter(observations, box) is None

    observations = [{"candidates": [{"country": "GB", "lon": 0.0,
                                      "lat": 50.0, "score": 90.0}]},
                    {"candidates": [{"country": "DE", "lon": 0.0,
                                      "lat": 50.0, "score": 5.0}]},
                    {"candidates": [{"country": "IE", "lon": 0.0,
                                      "lat": 50.0, "score": 5.0}]}]
    assert georef._proposal_country_filter(observations, box) == ["GB"]


def test_georef_fit_and_word_coordinates():
    width, height = 10000, 6000
    positions = [(800, 600), (3000, 500), (5600, 800), (9000, 700),
                 (1000, 5200), (3500, 5400), (6500, 5000), (9200, 5300)]
    words = []
    rows = []
    for index, (x, y) in enumerate(positions):
        name = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel"][index]
        lon = 15.0 + x * 0.0001
        lat = 50.0 - y * 0.00008
        rows.append((name, (x, y, lon, lat)))
        words.append({"id": f"w{index + 1:05d}", "text": name, "confidence": 0.95,
                      "polygon": [[x - 10, y - 5], [x + 10, y - 5], [x + 10, y + 5], [x - 10, y + 5]],
                      "zone": "map", "group_id": index})
    result = {"size_wh": [width, height], "words": words, "groups": []}
    found = georef.georeference(result, gazetteer=FixtureGazetteer(dict(rows)))
    assert found["status"] == "found", found.get("reason")
    assert found["summary"]["inliers"] == len(positions)
    assert len(found["word_points"]) == len(positions)
    center = georef.pixel_to_geo(found, width / 2, height / 2)
    recovered = georef.geo_to_pixel(found, *center)
    assert np.allclose(recovered, [width / 2, height / 2], atol=1e-3)
    assert all(math.isfinite(word["lat"]) and math.isfinite(word["lon"]) for word in words)
    geojson = georef.geojson(found, map_id="test-map")
    assert geojson["type"] == "FeatureCollection"
    assert sum(feature["properties"].get("kind") == "word" for feature in geojson["features"]) == len(positions)


def test_region_proposals_include_votes_and_fitted_windows():
    width, height = 10000, 6000
    positions = [(800, 600), (3000, 500), (5600, 800), (9000, 700),
                 (1000, 5200), (3500, 5400), (6500, 5000), (9200, 5300)]
    words = []
    rows = []
    names = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel"]
    for index, (x, y) in enumerate(positions):
        name = names[index]
        lon = 15.8 + x * 0.00001
        lat = 49.96 - y * 0.000018
        rows.append((name, (x, y, lon, lat)))
        words.append({"id": f"w{index + 1:05d}", "text": name, "confidence": 0.95,
                      "polygon": [[x - 10, y - 5], [x + 10, y - 5], [x + 10, y + 5], [x - 10, y + 5]],
                      "zone": "map"})
    result = {"size_wh": [width, height], "words": words, "groups": []}
    proposals = georef._generate_region_proposals(result, FixtureGazetteer(dict(rows)), seed=0)
    assert proposals
    assert any(row["source"] == "fit-hypothesis" for row in proposals)
    assert any(row["source"] == "fuzzy-votes" for row in proposals)
    assert all(row["box"][0] < row["box"][2] and row["box"][1] < row["box"][3]
               for row in proposals)
    assert all(row["box"][2] - row["box"][0] < 10 for row in proposals)


class WindowGazetteer(georef.Gazetteer):
    def __init__(self, rows):
        self.rows = rows
        self.region = None
        self.metadata = {"coverage": "test"}
        self.applied_regions = []

    def set_region(self, region):
        self.region = region
        self.applied_regions.append(region)

    def exact_aliases(self, forms):
        return self.places_for_keys(forms)

    def fuzzy_keys(self, forms, limit=700):
        return []

    def places_for_keys(self, keys):
        result = []
        for row in self.rows:
            if row["matched_key"] not in keys:
                continue
            if self.region and self.region.get("bbox"):
                west, south, east, north = self.region["bbox"]
                if not (west <= row["lon"] <= east and south <= row["lat"] <= north):
                    continue
            result.append(row)
        return result


def test_fine_search_requeries_top_candidates_inside_proposal_window(monkeypatch):
    rows = []
    for index in range(7):
        rows.append({"id": f"far{index}", "name": "Alphaville", "alias": "Alphaville",
                     "matched_key": "alphaville", "lat": 40.0 + index, "lon": 5.0 + index,
                     "feature_class": "P", "feature_code": "PPL", "population": 10000 - index,
                     "weight": 1.0})
    rows.append({"id": "local", "name": "Alphaville", "alias": "Alphaville",
                 "matched_key": "alphaville", "lat": 49.2, "lon": 16.5,
                 "feature_class": "P", "feature_code": "PPL", "population": 0,
                 "weight": 1.0})
    gazetteer = WindowGazetteer(rows)
    assert "local" not in {row["id"] for row in georef.NameMatcher(gazetteer).match("Alphaville")}
    bbox = [16.0, 48.8, 17.0, 49.6]
    monkeypatch.setattr(georef, "_generate_region_proposals",
                        lambda *_args, **_kwargs: [{"box": bbox, "source": "test", "score": 1.0}])
    captured = []
    original_observations = georef._observations

    def record_observations(result, matcher):
        observations = original_observations(result, matcher)
        captured.extend(observations)
        return []

    monkeypatch.setattr(georef, "_observations", record_observations)
    result = {"size_wh": [1000, 800], "words": [{"id": "w1", "text": "Alphaville",
              "confidence": 0.99, "polygon": [[10, 10], [20, 10], [20, 20], [10, 20]],
              "zone": "map"}], "groups": []}
    georef_result = georef._georeference_with_gazetteer(result, gazetteer, 0, None, None, True)
    assert {"bbox": bbox} in gazetteer.applied_regions
    assert gazetteer.region is None
    assert captured[0]["candidates"][0]["id"] == "local"
    assert georef_result["search"]["chosen_proposal"]["source"] == "test"
    assert georef_result["search"]["proposals"][0]["evaluated"] is True


def test_search_metadata_lists_proposals_skipped_after_strong_fit(monkeypatch):
    gazetteer = WindowGazetteer([])
    proposals = [
        {"box": [15.0, 49.0, 16.0, 50.0], "source": "fit-hypothesis", "score": 3.0},
        {"box": [16.0, 49.0, 17.0, 50.0], "source": "fuzzy-votes", "score": 2.0},
        {"box": [17.0, 49.0, 18.0, 50.0], "source": "fuzzy-votes", "score": 1.0},
    ]
    monkeypatch.setattr(georef, "_generate_region_proposals", lambda *_args, **_kwargs: proposals)
    monkeypatch.setattr(georef, "_observations", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(georef, "_georeference_region", lambda *_args, **_kwargs: {
        "status": "found", "summary": {"inliers": 10, "confidence": 0.9}, "matches": []})
    result = {"size_wh": [1000, 800], "words": [], "groups": []}
    georef_result = georef._georeference_with_gazetteer(result, gazetteer, 0, None, None, True)
    rows = georef_result["search"]["proposals"]
    assert len(rows) == 3
    assert [row["evaluated"] for row in rows] == [True, False, False]
    assert rows[1]["seconds"] is None
    assert georef_result["search"]["chosen_proposal"] == rows[0]


def test_label_anchors_include_both_ends_of_the_label():
    polygon = [[100.0, 50.0], [400.0, 50.0], [400.0, 80.0], [100.0, 80.0]]
    anchors = georef._label_anchors(polygon, 250.0, 65.0)
    assert anchors[0] == [250.0, 65.0]
    ends = sorted(round(x) for x, _y in anchors[1:])
    assert ends == [100, 400]
    assert all(round(y) == 65 for _x, y in anchors[1:])
