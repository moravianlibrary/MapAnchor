import zipfile
from pathlib import Path

from mapanchor import gazetteer, georef


def _row(place_id, name, ascii_name, alternates, latitude, longitude,
         feature_class="P", feature_code="PPL", country="CZ", population=1000):
    fields = [str(place_id), name, ascii_name, alternates, str(latitude), str(longitude),
              feature_class, feature_code, country, "", "", "", "", "", str(population),
              "0", "", "", ""]
    return "\t".join(fields) + "\n"


def _zip(path, member_name, rows):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member_name, rows)


def _country_info(path):
    rows = [
        ["CZ", "CZE", "203", "EZ", "Czechia", "Prague", "78866", "10700000", "EU"],
        ["US", "USA", "840", "US", "United States", "Washington", "9833520", "331000000", "NA"],
        ["JP", "JPN", "392", "JA", "Japan", "Tokyo", "377930", "125000000", "AS"],
    ]
    path.write_text("#ISO\tISO3\tISO-Numeric\tfips\tCountry\tCapital\tArea\tPopulation\tContinent\n" +
                    "".join("\t".join(row) + "\n" for row in rows), encoding="utf-8")


def test_coverage_presets_and_region_parsing(tmp_path):
    _country_info(tmp_path / "countryInfo.txt")
    europe_med = gazetteer.parse_coverage("europe-med")
    assert len(europe_med["countries"]) == 62
    assert europe_med["bbox"] == [-32.0, 27.0, 60.0, 72.0]
    assert gazetteer.parse_coverage("central-europe")["countries"] == ["AT", "CZ", "DE", "HU", "PL", "SI", "SK"]
    assert gazetteer.parse_coverage("europe", tmp_path)["countries"] == ["CZ"]
    assert gazetteer.parse_coverage("americas", tmp_path)["countries"] == ["US"]
    assert gazetteer.parse_coverage("world", tmp_path)["countries"] == ["CZ", "JP", "US"]
    assert gazetteer.parse_coverage("CZ,SK")["countries"] == ["CZ", "SK"]
    assert gazetteer.parse_region("CZ,SK", {"CZ", "SK"}) == {"countries": ["CZ", "SK"]}
    assert gazetteer.parse_region("bbox=-32,27,60,72") == {"bbox": [-32.0, 27.0, 60.0, 72.0]}
    try:
        gazetteer.parse_region("US", {"CZ"})
    except ValueError as exc:
        assert "not available" in str(exc)
    else:
        raise AssertionError("country outside active coverage was accepted")


def test_install_local_archive_compacts_aliases_and_rollback(tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    _zip(source_dir / "CZ.zip", "CZ.txt",
         _row(1, "Brno", "Brno", "Brunn,Brünn", 49.2, 16.6) +
         _row(2, "NoFeature", "NoFeature", "", 49.0, 16.0, "S", "STM", "CZ", 0) +
         _row(3, "Unusable", "Unusable", "甲", 49.1, 16.1))
    _zip(source_dir / "SK.zip", "SK.txt",
         _row(4, "Nitra", "Nitra", "Nyitra", 48.3, 18.1, country="SK"))
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "false")
    cz = gazetteer.install_gazetteer("CZ", from_dir=source_dir)
    assert cz["coverage"] == "CZ"
    assert cz["fetched_at"]
    assert cz["content_hash"]
    assert cz["source_sha256"]["CZ.zip"]
    assert Path(tmp_path / "data" / "gazetteer" / cz["version_id"] / "index.sqlite3").is_file()
    assert gazetteer.active_summary()["version_id"] == cz["version_id"]
    index = gazetteer.Gazetteer()
    aliases = index.exact_aliases(georef.normalize_forms("Brünn"))
    assert len(aliases) == 1
    assert aliases[0]["name"] == "Brno"
    assert aliases[0]["country"] == "CZ"
    index.set_region({"bbox": [16.4, 49.0, 16.8, 49.4]})
    assert len(index.exact_aliases(georef.normalize_forms("Brünn"))) == 1
    assert index.fuzzy_keys(georef.normalize_forms("Brünn"))
    index.set_region({"bbox": [-1.0, -1.0, 1.0, 1.0]})
    assert not index.exact_aliases(georef.normalize_forms("Brünn"))
    assert not index.exact_aliases(georef.normalize_forms("NoFeature"))
    index.close()
    sk = gazetteer.install_gazetteer("SK", from_dir=source_dir)
    assert sk["coverage"] == "SK"
    assert gazetteer.active_summary()["version_id"] == sk["version_id"]
    rolled_back = gazetteer.rollback_gazetteer()
    assert rolled_back["version_id"] == cz["version_id"]


def test_file_url_download_and_allcountries_filtering(tmp_path, monkeypatch):
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    _zip(mirror / "CZ.zip", "CZ.txt", _row(10, "Brno", "Brno", "Brunn", 49.2, 16.6))
    _zip(mirror / "allCountries.zip", "allCountries.txt",
         _row(11, "Praha", "Praha", "Prague", 50.1, 14.4, country="CZ") +
         _row(12, "Tokyo", "Tokyo", "Tokio", 35.7, 139.7, country="JP") +
         _row(13, "Boston", "Boston", "", 42.3, -71.1, country="US"))
    _country_info(mirror / "countryInfo.txt")
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAPANCHOR_GEONAMES_URL", mirror.as_uri() + "/")
    monkeypatch.setenv("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "false")
    downloaded = gazetteer.install_gazetteer("CZ")
    assert downloaded["source_sha256"]["CZ.zip"]
    world = gazetteer.install_gazetteer("world", from_dir=mirror)
    index = gazetteer.Gazetteer()
    rows = index.db.execute("SELECT country_id,name FROM places ORDER BY country_id").fetchall()
    assert [(index.country_codes[row["country_id"]], row["name"]) for row in rows] == [("CZ", "Praha"), ("JP", "Tokyo"), ("US", "Boston")]
    assert set(world["countries"]) == {"CZ", "JP", "US"}
    index.close()


def test_missing_index_marks_georef_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "false")
    result = {"size_wh": [100, 100], "words": [], "groups": []}
    block = georef.georeference(result)
    assert block["status"] == "unavailable"
    assert "install --coverage europe-med" in block["reason"]


def test_install_reports_progress_for_downloads_and_index(tmp_path, monkeypatch, capsys):
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    _zip(mirror / "CZ.zip", "CZ.txt", _row(1, "Brno", "Brno", "Brunn", 49.2, 16.6))
    _zip(mirror / "SK.zip", "SK.txt", _row(2, "Nitra", "Nitra", "", 48.3, 18.1, country="SK"))
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAPANCHOR_GEONAMES_URL", mirror.as_uri() + "/")
    events = []
    gazetteer.install_gazetteer("CZ,SK", progress=lambda *event: events.append(event))
    assert ("downloading GeoNames", 1, 2, None) in events and ("downloading GeoNames", 2, 2, None) in events
    assert ("reading places", 2, 2, None) in events
    stages = [event[0] for event in events]
    order = ["downloading GeoNames", "reading places", "collecting names", "indexing name fragments",
             "linking names", "sorting by country", "compacting the index"]
    assert [stage for index, stage in enumerate(stages) if index == 0 or stages[index - 1] != stage] == order
    monkeypatch.setattr(gazetteer, "BYTE_PROGRESS_MIN_BYTES", 1)
    monkeypatch.setenv("MAPANCHOR_DATA_DIR", str(tmp_path / "data2"))
    events.clear()
    gazetteer.install_gazetteer("CZ", progress=lambda *event: events.append(event))
    assert events[0][0] == "downloading CZ.zip" and events[0][3] == "MB"

    from mapanchor import cli

    printer = cli._progress_printer()
    printer("downloading GeoNames", 1, 3)
    printer("downloading GeoNames", 2, 3)
    printer("downloading GeoNames", 3, 3)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "[1/3] downloading GeoNames"
    assert lines[1].startswith("[2/3] downloading GeoNames ETA ")
    assert lines[2] == "[3/3] downloading GeoNames"
