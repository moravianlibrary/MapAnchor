from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

GEOREF_VERSION = 4
INDEX_SCHEMA_VERSION = 6
EARTH_RADIUS_M = 6378137.0
MIN_NAME_LENGTH = 4
TOP_K = 5
MIN_INLIERS = 6
RANSAC_TRIALS = 8000
DEFAULT_COVERAGE = "europe-med"
BYTE_PROGRESS_MIN_BYTES = 20_000_000
COUNTRY_GRAM_CHUNKS = 40
PROGRESS_STAGES = (("downloading", 5), ("reading places", 25), ("collecting names", 2),
                   ("indexing name fragments", 8), ("linking names", 20), ("sorting by country", 38),
                   ("compacting the index", 2))
EUROPE_MED_COUNTRIES = tuple(sorted(("AL AD AT BY BE BA BG HR CY CZ DK EE FI FR DE GR HU IS IE IT XK LV LI LT LU MT MD MC ME NL MK NO PL PT RO RU SM RS SK SI ES SE CH UA GB VA GI FO IM JE GG AX TR SY LB IL PS EG LY TN DZ MA").split()))
CENTRAL_EUROPE_COUNTRIES = ("AT", "CZ", "DE", "HU", "PL", "SI", "SK")
EUROPE_MED_BBOX = (-32.0, 27.0, 60.0, 72.0)
CONTINENTS = {"europe": {"EU"}, "asia": {"AS"}, "africa": {"AF"},
              "americas": {"NA", "SA"}, "oceania": {"OC"}, "world": set()}
STOP_NAMES = {"dorf", "berg", "bach", "fluss", "fl", "mhf", "mhd", "bf", "bhf",
              "bahnhof", "station", "kirche", "schloss", "wald", "waldung", "feld",
              "muhle", "muehle", "brucke", "bruecke", "strasse", "str", "platz",
              "sankt", "sanct", "st", "bergwerk", "guter", "gut", "haus", "hof",
              "forst", "teich", "see", "flusslauf", "flussgebiet", "hohe", "nieder"}


def _data_dir():
    return Path(os.environ.get("MAPANCHOR_DATA_DIR") or Path.home() / ".local" / "share" / "mapanchor").expanduser()


def _builtin_dir():
    value = os.environ.get("MAPANCHOR_BUILTIN_GAZETTEER_DIR")
    return Path(value).expanduser() if value else None


def _truthy(value):
    return str(value).strip().casefold() not in {"0", "false", "no", "off"}


def _base_url():
    return os.environ.get("MAPANCHOR_GEONAMES_URL", "https://download.geonames.org/export/dump/").rstrip("/") + "/"


def _read_country_info(path):
    rows = {}
    with Path(path).open(encoding="utf-8") as stream:
        for raw in stream:
            if not raw.strip() or raw.startswith("#"):
                continue
            fields = raw.rstrip("\r\n").split("\t")
            if len(fields) > 8 and re.fullmatch(r"[A-Z]{2}", fields[0]):
                rows[fields[0]] = {"name": fields[4], "continent": fields[8]}
    return rows


def _country_info_path(source_dir=None):
    if source_dir is not None:
        path = Path(source_dir) / "countryInfo.txt"
        if path.is_file():
            return path
    return None


def parse_coverage(coverage, source_dir=None):
    tokens = [part.strip().casefold() for part in str(coverage).split(",") if part.strip()]
    if not tokens:
        raise ValueError("coverage must name at least one preset or ISO country code")
    info_path = _country_info_path(source_dir)
    if any(token in CONTINENTS for token in tokens) and any(token in {"europe", "asia", "africa", "americas", "oceania", "world"} for token in tokens):
        if info_path is None:
            raise ValueError("continent coverage needs countryInfo.txt from GeoNames")
        country_info = _read_country_info(info_path)
    else:
        country_info = {}
    countries = set()
    bbox = None
    names = []
    for token in tokens:
        if token == "europe-med":
            countries.update(EUROPE_MED_COUNTRIES)
            bbox = EUROPE_MED_BBOX
            names.append("europe-med")
        elif token == "central-europe":
            countries.update(CENTRAL_EUROPE_COUNTRIES)
            names.append("central-europe")
        elif token in CONTINENTS:
            if token == "world":
                countries.update(country_info)
            else:
                countries.update(code for code, row in country_info.items()
                                 if row["continent"] in CONTINENTS[token])
            names.append(token)
        elif re.fullmatch(r"[a-z]{2}", token):
            countries.add(token.upper())
            names.append(token.upper())
        else:
            raise ValueError(f"unknown coverage preset or country code: {token}")
    if not countries:
        raise ValueError(f"coverage has no countries: {coverage}")
    canonical = ",".join(sorted(set(names)))
    return {"coverage": canonical, "countries": sorted(countries),
            "bbox": list(bbox) if bbox else None}


def parse_region(value, available_countries=None):
    if value is None or str(value).strip() == "":
        return None
    raw = str(value).strip()
    if raw.casefold().startswith("bbox="):
        pieces = raw[5:].split(",")
        if len(pieces) != 4:
            raise ValueError("bbox must be bbox=minlon,minlat,maxlon,maxlat")
        try:
            west, south, east, north = map(float, pieces)
        except ValueError as exc:
            raise ValueError("bbox coordinates must be numbers") from exc
        if not all(math.isfinite(v) for v in (west, south, east, north)):
            raise ValueError("bbox coordinates must be finite")
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError("bbox must satisfy -180 <= minlon < maxlon <= 180 and -90 <= minlat < maxlat <= 90")
        return {"bbox": [west, south, east, north]}
    countries = [part.strip().upper() for part in raw.split(",")]
    if not countries or any(not re.fullmatch(r"[A-Z]{2}", code) for code in countries):
        raise ValueError("region must be comma-separated ISO country codes or bbox=minlon,minlat,maxlon,maxlat")
    if available_countries is not None:
        missing = sorted(set(countries) - set(available_countries))
        if missing:
            raise ValueError(f"region country codes are not available in the active gazetteer: {', '.join(missing)}")
    return {"countries": sorted(set(countries))}


def _active_pointer(root):
    if root is None:
        return None
    pointer = root / "active"
    if not pointer.is_file():
        return None
    version = pointer.read_text(encoding="utf-8").strip()
    candidate = root / "gazetteer" / version / "index.sqlite3"
    if candidate.is_file():
        return candidate
    return None


def active_index_path():
    data_index = _active_pointer(_data_dir())
    if data_index:
        return data_index
    return _active_pointer(_builtin_dir())


def _metadata(path):
    if path is None:
        return None
    manifest = path.parent / "manifest.json"
    if manifest.is_file():
        return json.loads(manifest.read_text(encoding="utf-8"))
    db = sqlite3.connect(path)
    try:
        return {key: value for key, value in db.execute("SELECT key,value FROM meta")}
    finally:
        db.close()


def active_summary():
    path = active_index_path()
    if path is None:
        return None
    metadata = _metadata(path) or {}
    return {"version_id": path.parent.name, "coverage": metadata.get("coverage"),
            "countries": metadata.get("countries") or [], "fetched_at": metadata.get("fetched_at"),
            "index_bytes": path.stat().st_size, "places": metadata.get("places"),
            "aliases": metadata.get("aliases"), "content_hash": metadata.get("content_hash")}


def available_countries():
    summary = active_summary()
    if summary:
        return set(summary["countries"])
    return set(EUROPE_MED_COUNTRIES)


def _download(name, target, progress=None):
    request = urllib.request.Request(_base_url() + name, headers={"User-Agent": f"MapAnchor/{__version__}"})
    with urllib.request.urlopen(request, timeout=180) as response, Path(target).open("wb") as stream:
        try:
            size = int(response.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            size = 0
        if progress is None or size < BYTE_PROGRESS_MIN_BYTES:
            shutil.copyfileobj(response, stream, length=1 << 20)
            return
        done = 0
        megabytes = max(1, round(size / 1e6))
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            stream.write(chunk)
            done += len(chunk)
            progress(f"downloading {name}", min(megabytes, round(done / 1e6)), megabytes, "MB")


def _source_archives(spec, source_dir, temporary_dir, progress=None):
    source_dir = Path(source_dir) if source_dir else None
    all_mode = len(spec["countries"]) >= 120
    paths = {}
    names = ["allCountries.zip"] if all_mode else [f"{code}.zip" for code in spec["countries"]]
    if spec["coverage"] in {"world"}:
        names = ["allCountries.zip"]
    if source_dir is not None:
        for name in names:
            path = source_dir / name
            if not path.is_file():
                if name == "allCountries.zip":
                    raise FileNotFoundError(f"{path} is missing")
                raise FileNotFoundError(f"GeoNames source is missing: {name}")
            paths[name] = path
        return paths, source_dir
    Path(temporary_dir).mkdir(parents=True, exist_ok=True)
    country_info = Path(temporary_dir) / "countryInfo.txt"
    if any(token in spec["coverage"].split(",") for token in ("europe", "asia", "africa", "americas", "oceania", "world")) and not country_info.exists():
        _download("countryInfo.txt", country_info)
    for index, name in enumerate(names, 1):
        path = Path(temporary_dir) / name
        _download(name, path, progress if len(names) == 1 else None)
        paths[name] = path
        if progress and len(names) > 1:
            progress("downloading GeoNames", index, len(names), None)
    return paths, Path(temporary_dir)


def _canonical(value):
    raw = str(value).replace("ſ", "s").replace("ß", "ss").replace("ẞ", "ss")
    normalized = __import__("unicodedata").normalize("NFKD", raw.casefold())
    base = re.sub(r"[^a-z0-9]+", "", "".join(c for c in normalized if not __import__("unicodedata").combining(c)))
    if not base:
        return ""
    historical = base
    for old, new in (("teutsch", "deutsch"), ("tsch", "c"), ("cz", "c"), ("tz", "c"),
                     ("sch", "s"), ("ie", "i"), ("w", "v"), ("y", "i"), ("ck", "k"), ("ph", "f")):
        historical = historical.replace(old, new)
    return re.sub(r"(.)\1+", r"\1", historical)


def _grams(value):
    n = 3 if len(value) >= 6 else 2
    return tuple(sorted({value[i:i + n] for i in range(max(1, len(value) - n + 1))})) if len(value) >= n else (value,)


def _feature_weight(feature_class):
    return {"P": 1.0, "H": 0.58, "T": 0.54, "A": 0.42}.get(feature_class, 0.0)


def _build_index(path, archives, spec, fetched_at, progress=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="gazetteer-", suffix=".sqlite3", dir=path.parent)
    os.close(fd)
    temp = Path(temp_name)
    bbox = spec["bbox"]
    place_count = 0
    try:
        db = sqlite3.connect(temp)
        db.executescript("""
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE places (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
                feature_class TEXT NOT NULL, feature_code TEXT NOT NULL,
                population INTEGER NOT NULL, weight REAL NOT NULL, country_id INTEGER NOT NULL
            );
            CREATE TABLE alias_staging (key TEXT NOT NULL, place_id INTEGER NOT NULL,
                PRIMARY KEY (key, place_id)) WITHOUT ROWID;
            CREATE TABLE name_keys (name_id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE);
            CREATE TABLE gram_vocab (gram_id INTEGER PRIMARY KEY, gram TEXT NOT NULL UNIQUE);
            CREATE TABLE aliases (name_id INTEGER NOT NULL, place_id INTEGER NOT NULL,
                PRIMARY KEY (name_id, place_id)) WITHOUT ROWID;
            CREATE TABLE grams (gram_id INTEGER NOT NULL, name_id INTEGER NOT NULL,
                PRIMARY KEY (gram_id, name_id)) WITHOUT ROWID;
        """)
        place_rows = []
        alias_rows = []
        selected_countries = set(spec["countries"])
        country_ids = {code: index for index, code in enumerate(spec["countries"], 1)}
        for archive_index, (archive_name, archive_path) in enumerate(archives.items(), 1):
            if progress:
                progress("reading places", archive_index, len(archives), None)
            with zipfile.ZipFile(archive_path) as archive:
                broken = archive.testzip()
                if broken is not None:
                    raise ValueError(f"GeoNames archive {archive_name} failed CRC check at {broken}")
                members = [name for name in archive.namelist()
                           if name.lower().endswith(".txt") and not name.lower().startswith("readme")]
                for member in members:
                    with archive.open(member) as stream:
                        for raw in stream:
                            fields = raw.decode("utf-8", "replace").rstrip("\r\n").split("\t")
                            if len(fields) < 15:
                                continue
                            place_id, name, ascii_name, alternate = fields[:4]
                            country = fields[8].upper() if len(fields) > 8 else ""
                            if archive_name != "allCountries.zip":
                                country = Path(archive_name).stem.upper()
                            if country not in selected_countries:
                                continue
                            try:
                                lat, lon = float(fields[4]), float(fields[5])
                                population = max(0, int(fields[14] or 0))
                            except ValueError:
                                continue
                            if bbox and not (bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]):
                                continue
                            feature_class, feature_code = fields[6], fields[7]
                            weight = _feature_weight(feature_class)
                            if not weight or not name:
                                continue
                            try:
                                key_id = int(place_id)
                            except ValueError:
                                continue
                            pop_boost = min(0.08, math.log10(population + 1) * 0.01) if feature_class == "P" else 0.0
                            place_rows.append((key_id, name, lat, lon, feature_class, feature_code,
                                               population, weight + pop_boost, country_ids[country]))
                            names = {name, ascii_name}
                            names.update(part.strip() for part in alternate.split(",") if part.strip())
                            for alias in names:
                                key = _canonical(alias)
                                if MIN_NAME_LENGTH <= len(key) <= 64:
                                    alias_rows.append((key, key_id))
                            if len(place_rows) >= 4000:
                                db.executemany("INSERT OR IGNORE INTO places VALUES (?,?,?,?,?,?,?,?,?)", place_rows)
                                db.executemany("INSERT OR IGNORE INTO alias_staging VALUES (?,?)", alias_rows)
                                place_count += len(place_rows)
                                place_rows.clear()
                                alias_rows.clear()
        if place_rows:
            db.executemany("INSERT OR IGNORE INTO places VALUES (?,?,?,?,?,?,?,?,?)", place_rows)
            place_count += len(place_rows)
        if alias_rows:
            db.executemany("INSERT OR IGNORE INTO alias_staging VALUES (?,?)", alias_rows)
        if progress:
            progress("collecting names", 1, 1, None)
        db.execute("INSERT OR IGNORE INTO name_keys(key) SELECT DISTINCT key FROM alias_staging")
        db.execute("INSERT OR IGNORE INTO aliases(name_id,place_id) SELECT n.name_id,s.place_id FROM alias_staging s JOIN name_keys n ON n.key=s.key")
        db.execute("DROP TABLE alias_staging")
        name_rows = list(db.execute("SELECT name_id,key FROM name_keys"))
        gram_buffer = []
        step = max(1, len(name_rows) // 20)
        for row_index, (_name_id, key) in enumerate(name_rows, 1):
            if progress and (row_index % step == 0 or row_index == len(name_rows)):
                progress("indexing name fragments", row_index, len(name_rows), None)
            gram_buffer.extend((gram,) for gram in _grams(key))
            if len(gram_buffer) >= 20000:
                db.executemany("INSERT OR IGNORE INTO gram_vocab(gram) VALUES (?)", gram_buffer)
                gram_buffer.clear()
        if gram_buffer:
            db.executemany("INSERT OR IGNORE INTO gram_vocab(gram) VALUES (?)", gram_buffer)
        db.commit()
        gram_ids = {gram: gram_id for gram_id, gram in db.execute("SELECT gram_id,gram FROM gram_vocab")}
        buffer = []
        for row_index, (name_id, key) in enumerate(name_rows, 1):
            if progress and (row_index % step == 0 or row_index == len(name_rows)):
                progress("linking names", row_index, len(name_rows), None)
            buffer.extend((gram_ids[gram], name_id) for gram in _grams(key))
            if len(buffer) >= 20000:
                db.executemany("INSERT OR IGNORE INTO grams VALUES (?,?)", buffer)
                buffer.clear()
        if buffer:
            db.executemany("INSERT OR IGNORE INTO grams VALUES (?,?)", buffer)
        if progress:
            progress("sorting by country", 0, COUNTRY_GRAM_CHUNKS, None)
        db.execute("CREATE INDEX aliases_place_idx ON aliases(place_id,name_id)")
        add_country_grams(db, progress)
        db.execute("DROP TABLE grams")
        db.execute("INSERT INTO meta VALUES ('version', ?)", (str(GEOREF_VERSION),))
        db.execute("INSERT INTO meta VALUES ('index_schema', ?)", (str(INDEX_SCHEMA_VERSION),))
        db.commit()
        place_count = db.execute("SELECT COUNT(*) FROM places").fetchone()[0]
        alias_count = db.execute("SELECT COUNT(*) FROM aliases").fetchone()[0]
        if progress:
            progress("compacting the index", 1, 1, None)
        db.execute("VACUUM")
        db.close()
        temp.replace(path)
        return {"places": place_count, "aliases": alias_count, "index_bytes": path.stat().st_size}
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def install_gazetteer(coverage=DEFAULT_COVERAGE, from_dir=None, keep_sources=False, activate=True, progress=None):
    source_dir = Path(from_dir).expanduser() if from_dir else None
    data_root = _data_dir()
    data_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="mapanchor-geonames-", dir=data_root))
    source_work = work / "sources"
    source_work.mkdir()
    try:
        tokens = {part.strip().casefold() for part in str(coverage).split(",")}
        needs_country_info = bool(tokens & {"europe", "asia", "africa", "americas", "oceania", "world"})
        if source_dir is None and needs_country_info:
            _download("countryInfo.txt", source_work / "countryInfo.txt")
        spec = parse_coverage(coverage, source_dir or source_work)
        source_paths, _ = _source_archives(spec, source_dir, source_work, progress)
        hashes = {}
        for name, source_path in source_paths.items():
            with zipfile.ZipFile(source_path) as archive:
                broken = archive.testzip()
                if broken is not None:
                    raise ValueError(f"GeoNames archive {name} failed CRC check at {broken}")
            digest = hashlib.sha256()
            with Path(source_path).open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
            hashes[name] = digest.hexdigest()
        country_info = (source_dir / "countryInfo.txt") if source_dir else source_work / "countryInfo.txt"
        if needs_country_info and country_info.is_file():
            digest = hashlib.sha256()
            with country_info.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
            hashes["countryInfo.txt"] = digest.hexdigest()
        content_hash = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        date = fetched_at[:10].replace("-", "")
        coverage_key = re.sub(r"[^a-z0-9]+", "-", spec["coverage"].casefold()).strip("-")
        version_id = f"{coverage_key}-{date}-{content_hash[:12]}-i{INDEX_SCHEMA_VERSION}"
        target_dir = data_root / "gazetteer" / version_id
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if not (target_dir / "index.sqlite3").is_file():
            stage_dir = Path(tempfile.mkdtemp(prefix=f".{version_id}-", dir=target_dir.parent))
            metadata = {"version_id": version_id, "coverage": spec["coverage"],
                        "countries": spec["countries"], "bbox": spec["bbox"],
                        "country_ids": {code: index for index, code in enumerate(spec["countries"], 1)},
                        "fetched_at": fetched_at, "content_hash": content_hash,
                        "source_sha256": hashes, "source_kind": "allCountries" if "allCountries.zip" in hashes else "country"}
            built = _build_index(stage_dir / "index.sqlite3", source_paths, spec, fetched_at, progress)
            metadata.update(built)
            (stage_dir / "manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            if keep_sources:
                (stage_dir / "sources").mkdir()
                for name, source_path in source_paths.items():
                    shutil.copy2(source_path, stage_dir / "sources" / name)
                if needs_country_info and country_info.is_file():
                    shutil.copy2(country_info, stage_dir / "sources" / "countryInfo.txt")
            try:
                stage_dir.rename(target_dir)
            except FileExistsError:
                shutil.rmtree(stage_dir, ignore_errors=True)
        if activate:
            root = data_root
            active = root / "active"
            previous = root / "previous"
            if active.is_file():
                prior_id = active.read_text(encoding="utf-8").strip()
                if prior_id != version_id:
                    _write_pointer(previous, prior_id)
            _write_pointer(active, version_id)
        return _metadata(target_dir / "index.sqlite3")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _write_pointer(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(str(value) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def update_gazetteer(progress=None):
    path = active_index_path()
    if path is None:
        raise FileNotFoundError("no active gazetteer to update")
    metadata = _metadata(path)
    coverage = metadata.get("coverage", DEFAULT_COVERAGE)
    return install_gazetteer(coverage=coverage, activate=True, progress=progress)


def rollback_gazetteer():
    root = _data_dir()
    active = root / "active"
    previous = root / "previous"
    if not previous.is_file():
        raise FileNotFoundError("no previous gazetteer version is available")
    old_active = active.read_text(encoding="utf-8").strip() if active.is_file() else ""
    previous_id = previous.read_text(encoding="utf-8").strip()
    if not (root / "gazetteer" / previous_id / "index.sqlite3").is_file():
        raise FileNotFoundError(f"previous gazetteer index is missing: {previous_id}")
    _write_pointer(active, previous_id)
    if old_active:
        _write_pointer(previous, old_active)
    else:
        previous.unlink(missing_ok=True)
    return active_summary()


def add_country_grams(db, progress=None):
    db.execute("DROP TABLE IF EXISTS country_grams")
    db.execute("CREATE TABLE country_grams (country_id INTEGER NOT NULL, gram_id INTEGER NOT NULL, "
               "name_id INTEGER NOT NULL, PRIMARY KEY (country_id,gram_id,name_id)) WITHOUT ROWID")
    low, high = db.execute("SELECT MIN(gram_id),MAX(gram_id) FROM grams").fetchone()
    if low is not None:
        total = db.execute("SELECT COUNT(*) FROM grams").fetchone()[0]
        chunks = max(1, min(COUNTRY_GRAM_CHUNKS, total // 20000))
        bounds = [low]
        for index in range(1, chunks):
            row = db.execute("SELECT gram_id FROM grams ORDER BY gram_id,name_id LIMIT 1 OFFSET ?",
                             (total * index // chunks,)).fetchone()
            if row[0] > bounds[-1]:
                bounds.append(row[0])
        bounds.append(high + 1)
        for index in range(len(bounds) - 1):
            db.execute("INSERT OR IGNORE INTO country_grams(country_id,gram_id,name_id) "
                       "SELECT DISTINCT p.country_id,g.gram_id,g.name_id FROM grams g "
                       "JOIN aliases a ON a.name_id=g.name_id JOIN places p ON p.id=a.place_id "
                       "WHERE g.gram_id>=? AND g.gram_id<?", (bounds[index], bounds[index + 1]))
            if progress:
                progress("sorting by country", index + 1, len(bounds) - 1, None)
    db.commit()


class Gazetteer:
    def __init__(self, path=None, progress=None):
        selected = Path(path) if path else active_index_path()
        if selected is None:
            if _truthy(os.environ.get("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "true")):
                metadata = install_gazetteer(DEFAULT_COVERAGE, progress=progress)
                selected = _data_dir() / "gazetteer" / metadata["version_id"] / "index.sqlite3"
            else:
                raise FileNotFoundError("gazetteer unavailable; install a coverage with 'mapanchor gazetteer install --coverage europe-med'")
        self.path = selected
        self.metadata = _metadata(selected) or {}
        self.country_ids = {str(code): int(value) for code, value in
                            (self.metadata.get("country_ids") or {}).items()}
        self.country_codes = {value: code for code, value in self.country_ids.items()}
        self.region = None
        self.db = sqlite3.connect(selected, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.execute("PRAGMA cache_size=-262144")
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS region_name_ids (name_id INTEGER PRIMARY KEY) WITHOUT ROWID")
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS region_grams (gram_id INTEGER NOT NULL, name_id INTEGER NOT NULL, PRIMARY KEY (gram_id,name_id)) WITHOUT ROWID")
        self.partitioned = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='country_grams'").fetchone() is not None
        self.region_country_ids = None
        self.all_country_ids = sorted(set(self.country_ids.values())) if self.partitioned else []

    def close(self):
        self.db.close()

    def fuzzy_keys(self, forms, limit=700):
        counts = {}
        for form in forms:
            grams = _grams(form)
            marks = ",".join("?" for _ in grams)
            if self.partitioned and (self.region_country_ids is not None or not self.region):
                country_ids = self.region_country_ids if self.region_country_ids is not None else self.all_country_ids
                gram_ids = [row[0] for row in self.db.execute(
                    f"SELECT gram_id FROM gram_vocab WHERE gram IN ({marks})", grams).fetchall()]
                if not gram_ids or not country_ids:
                    continue
                country_marks = ",".join("?" for _ in country_ids)
                id_marks = ",".join("?" for _ in gram_ids)
                query = (f"SELECT n.key,COUNT(DISTINCT g.gram_id) n FROM country_grams g "
                         f"JOIN name_keys n ON n.name_id=g.name_id WHERE g.country_id IN ({country_marks}) "
                         f"AND g.gram_id IN ({id_marks}) GROUP BY g.name_id ORDER BY n DESC LIMIT ?")
                rows = self.db.execute(query, (*country_ids, *gram_ids, limit)).fetchall()
            else:
                source = "temp.region_grams" if self.region else "grams"
                query = (f"SELECT n.key,COUNT(*) n FROM {source} g "
                         "JOIN gram_vocab v ON v.gram_id=g.gram_id "
                         f"JOIN name_keys n ON n.name_id=g.name_id WHERE v.gram IN ({marks}) "
                         "GROUP BY n.name_id ORDER BY COUNT(*) DESC LIMIT ?")
                rows = self.db.execute(query, (*grams, limit)).fetchall()
            for row in rows:
                counts[row["key"]] = max(counts.get(row["key"], 0), int(row["n"]))
        return sorted(counts.items(), key=lambda item: (-item[1], abs(len(item[0]) - len(forms[0])), item[0]))[:limit]

    def places_for_keys(self, keys):
        if not keys:
            return []
        found = {}
        filters = []
        filter_values = []
        region = self.region or {}
        countries = region.get("countries")
        boxes = region.get("boxes")
        bbox = region.get("bbox")
        if countries:
            country_ids = [self.country_ids[code] for code in countries if code in self.country_ids]
            if not country_ids:
                return []
            filters.append("p.country_id IN (" + ",".join("?" for _ in country_ids) + ")")
            filter_values.extend(country_ids)
        if bbox:
            filters.append("(p.lon BETWEEN ? AND ? AND p.lat BETWEEN ? AND ?)")
            filter_values.extend((bbox[0], bbox[2], bbox[1], bbox[3]))
        if boxes:
            filters.append("(" + " OR ".join("(p.lon BETWEEN ? AND ? AND p.lat BETWEEN ? AND ?)" for _ in boxes) + ")")
            for west, south, east, north in boxes:
                filter_values.extend((west, east, south, north))
        region_sql = " AND " + " AND ".join(filters) if filters else ""
        for start in range(0, len(keys), 300):
            part = keys[start:start + 300]
            marks = ",".join("?" for _ in part)
            rows = self.db.execute(
                f"SELECT p.*,p.name alias,n.key matched_key FROM name_keys n "
                f"JOIN aliases a ON a.name_id=n.name_id JOIN places p ON p.id=a.place_id "
                f"WHERE n.key IN ({marks}){region_sql}",
                (*part, *filter_values)).fetchall()
            for row in rows:
                value = dict(row)
                value["country"] = self.country_codes.get(int(row["country_id"]), "")
                found[(row["id"], row["matched_key"])] = value
        return list(found.values())

    def exact_aliases(self, forms):
        return self.places_for_keys(list(forms))

    def set_region(self, region):
        self.region = region
        self.region_country_ids = None
        self.db.execute("DELETE FROM temp.region_name_ids")
        self.db.execute("DELETE FROM temp.region_grams")
        if (region and self.partitioned and region.get("countries")
                and not region.get("bbox") and not region.get("boxes")):
            ids = sorted({self.country_ids[code] for code in region["countries"] if code in self.country_ids})
            if ids:
                self.region_country_ids = ids
                self.db.commit()
                return
        if not region:
            self.db.commit()
            return
        filters = []
        values = []
        countries = region.get("countries")
        boxes = region.get("boxes")
        bbox = region.get("bbox")
        if countries:
            country_ids = [self.country_ids[code] for code in countries if code in self.country_ids]
            if not country_ids:
                self.region = {"countries": []}
                self.db.commit()
                return
            filters.append("p.country_id IN (" + ",".join("?" for _ in country_ids) + ")")
            values.extend(country_ids)
        if bbox:
            filters.append("(p.lon BETWEEN ? AND ? AND p.lat BETWEEN ? AND ?)")
            values.extend((bbox[0], bbox[2], bbox[1], bbox[3]))
        if boxes:
            filters.append("(" + " OR ".join("(p.lon BETWEEN ? AND ? AND p.lat BETWEEN ? AND ?)" for _ in boxes) + ")")
            for west, south, east, north in boxes:
                values.extend((west, east, south, north))
        if not filters:
            self.region = None
            self.db.commit()
            return
        self.db.execute(
            "INSERT OR IGNORE INTO temp.region_name_ids(name_id) "
            "SELECT a.name_id FROM places p NOT INDEXED "
            "JOIN aliases a INDEXED BY aliases_place_idx ON a.place_id=p.id "
            "WHERE " + " AND ".join(filters), values)
        self.db.execute(
            "INSERT OR IGNORE INTO temp.region_grams(gram_id,name_id) "
            f"SELECT {'DISTINCT ' if self.partitioned else ''}g.gram_id,g.name_id FROM {'country_grams' if self.partitioned else 'grams'} g "
            "JOIN temp.region_name_ids r ON r.name_id=g.name_id")
        self.db.commit()
