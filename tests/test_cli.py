import json
import subprocess
import sys

import pytest

from conftest import PLACES
from mapanchor import cli


def _run(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["mapanchor", *map(str, arguments)])
    cli.main()


def test_single_file_writes_every_requested_format(tiny_gazetteer, labels_alto, tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    _run(monkeypatch, labels_alto, "--out-dir", out, "--format", "json,geojson,gcp,worldfile,iiif,csv",
         "--region", "CZ", "--iiif-source", "https://example.org/iiif/sheet")
    names = sorted(path.name for path in out.iterdir())
    assert names == ["sheet.csv", "sheet.geojson", "sheet.georef.json", "sheet.json", "sheet.points", "sheet.wld"]
    result = json.loads((out / "sheet.json").read_text(encoding="utf-8"))
    assert result["georef"]["status"] == "found"
    assert result["region"] == {"countries": ["CZ"]}
    annotation = json.loads((out / "sheet.georef.json").read_text(encoding="utf-8"))
    assert annotation["target"]["source"]["id"] == "https://example.org/iiif/sheet"
    assert f"found, {len(PLACES)} control points" in capsys.readouterr().out


def test_directory_batch_reports_progress_and_skips_unlocated(tiny_gazetteer, labels_json, tmp_path, monkeypatch,
                                                              capsys):
    source = tmp_path / "labels"
    (source / "sub").mkdir(parents=True)
    (source / "a.json").write_text(labels_json.read_text(encoding="utf-8"), encoding="utf-8")
    (source / "sub" / "b.csv").write_text("text,x,y\nKostelany,700,500\n", encoding="utf-8")
    out = tmp_path / "out"
    _run(monkeypatch, source, "--out-dir", out, "--format", "json,gcp", "--size", "8000x6000")
    assert (out / "a.json").is_file() and (out / "a.points").is_file()
    assert (out / "sub" / "b.json").is_file() and not (out / "sub" / "b.points").exists()
    printed = capsys.readouterr().out
    assert "[1/2] a.json found" in printed and "[2/2] sub/b.csv not_found" in printed
    assert "ETA" in printed
    assert "Done: 1/2 georeferenced, 1 not located, 0 errors" in printed


def test_errors_exit_nonzero_and_bad_arguments_are_rejected(tiny_gazetteer, tmp_path, monkeypatch, capsys):
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(SystemExit) as failure:
        _run(monkeypatch, broken, "--out-dir", tmp_path / "out")
    assert failure.value.code == 1
    assert "invalid JSON" in capsys.readouterr().err
    for arguments in (["missing.json"], [broken, "--format", "pdf"], [broken, "--size", "big"],
                      [broken, "--region", "US"], [broken, "--image", tmp_path / "nope"]):
        with pytest.raises(SystemExit) as failure:
            _run(monkeypatch, *arguments)
        assert failure.value.code == 2


def test_image_is_matched_by_name(tmp_path):
    labels = tmp_path / "labels" / "sub" / "Map_7.alto.xml"
    labels.parent.mkdir(parents=True)
    labels.write_text("x", encoding="utf-8")
    assert cli._find_image(labels, labels.relative_to(tmp_path / "labels"), None) is None
    sibling = labels.parent / "map_7.JPG"
    sibling.write_bytes(b"x")
    assert cli._find_image(labels, labels.relative_to(tmp_path / "labels"), None) == sibling
    images = tmp_path / "images"
    (images / "sub").mkdir(parents=True)
    nested = images / "sub" / "Map_7.tif"
    nested.write_bytes(b"x")
    assert cli._find_image(labels, labels.relative_to(tmp_path / "labels"), images) == nested
    assert cli._find_image(labels, labels.relative_to(tmp_path / "labels"), nested) == nested


def test_gazetteer_status_and_module_entry_point(tiny_gazetteer, monkeypatch, capsys):
    _run(monkeypatch, "gazetteer", "status")
    assert json.loads(capsys.readouterr().out)["coverage"] == "CZ"
    completed = subprocess.run([sys.executable, "-m", "mapanchor.cli", "--version"], capture_output=True, text=True)
    assert completed.stdout.startswith("mapanchor ")
