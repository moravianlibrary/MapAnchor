import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import __version__

LABEL_SUFFIXES = (".alto.xml", ".page.xml", ".xml", ".json", ".csv", ".tsv")


def _duration(seconds):
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds}s"
    minutes, remainder = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m{remainder:02d}s"
    hours, remainder = divmod(minutes, 60)
    return f"{hours}h{remainder:02d}m"


BAR_WIDTH = 24


def _bar(fraction):
    filled = int(round(min(1.0, max(0.0, fraction)) * BAR_WIDTH))
    return "█" * filled + "░" * (BAR_WIDTH - filled)


def _overall(stage, fraction):
    from .gazetteer import PROGRESS_STAGES

    total = float(sum(weight for _, weight in PROGRESS_STAGES))
    before = 0.0
    for index, (name, weight) in enumerate(PROGRESS_STAGES, 1):
        if stage.startswith(name):
            return (before + weight * fraction) / total, index, len(PROGRESS_STAGES)
        before += weight
    return None


def _progress_printer(prefix="", stream=None):
    stream = stream or sys.stdout
    live = bool(getattr(stream, "isatty", lambda: False)())
    title = prefix.strip(" :") or "GeoNames setup"
    state = {"stage": None, "started": 0.0, "printed": 0.0, "first": 0, "width": 0, "open": False, "begun": None}

    def draw(text):
        if not live:
            print(text, file=stream, flush=True)
            return
        text = text[:max(20, shutil.get_terminal_size((100, 20)).columns - 1)]
        padding = " " * max(0, state["width"] - len(text))
        stream.write("\r" + text + padding)
        stream.flush()
        state["width"] = len(text)
        state["open"] = True

    def report(stage, current, total, unit=None):
        now = time.perf_counter()
        if state["begun"] is None:
            state["begun"] = now
        if stage != state["stage"]:
            state.update(stage=stage, started=now, printed=0.0, first=current)
        interval = 0.1 if live else 1.0
        if (unit or live) and current < total and now - state["printed"] < interval:
            return
        state["printed"] = now
        if live:
            fraction = min(1.0, current / total) if total else 1.0
            position = _overall(stage, fraction)
            if position is None:
                draw(f"{title} [{_bar(fraction)}] {int(fraction * 100):3d}% · {stage}")
                return
            whole, index, count = position
            elapsed = now - state["begun"]
            left = f" · about {_duration(elapsed / whole * (1.0 - whole))} left" if whole >= 0.03 and elapsed >= 3 else ""
            draw(f"{title} [{_bar(whole)}] {int(whole * 100):3d}% · step {index}/{count} {stage} {int(fraction * 100)}%{left}")
            return
        done = current - state["first"]
        eta = f" ETA {_duration((now - state['started']) / done * (total - current))}" if done > 0 and current < total else ""
        amount = f"{current}/{total} {unit}" if unit else f"{current}/{total}"
        draw(f"{prefix}[{amount}] {stage}{eta}")

    def close():
        if live and state["open"]:
            stream.write("\r" + " " * state["width"] + "\r")
            stream.flush()
            state.update(width=0, open=False)

    report.close = close
    return report


def _write_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(value, encoding="utf-8")
    temporary.replace(path)


def _gazetteer(argv):
    parser = argparse.ArgumentParser(prog="mapanchor gazetteer")
    commands = parser.add_subparsers(dest="command", required=True)
    install_parser = commands.add_parser("install")
    selection = install_parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--coverage")
    selection.add_argument("--countries")
    install_parser.add_argument("--from-dir", default=None)
    install_parser.add_argument("--keep-sources", action="store_true")
    commands.add_parser("update")
    commands.add_parser("status")
    commands.add_parser("rollback")
    args = parser.parse_args(argv)
    from . import gazetteer

    if args.command == "install":
        coverage = args.coverage if args.coverage is not None else args.countries
        progress = _progress_printer()
        try:
            value = gazetteer.install_gazetteer(coverage, from_dir=args.from_dir, keep_sources=args.keep_sources,
                                                progress=progress)
        finally:
            progress.close()
    elif args.command == "update":
        progress = _progress_printer()
        try:
            value = gazetteer.update_gazetteer(progress=progress)
        finally:
            progress.close()
    elif args.command == "rollback":
        value = gazetteer.rollback_gazetteer()
    else:
        value = gazetteer.active_summary()
        if value is None:
            print("No active gazetteer", flush=True)
            return
    print(json.dumps(value, ensure_ascii=False, indent=2), flush=True)


def _app(argv):
    parser = argparse.ArgumentParser(prog="mapanchor app",
                                     description="Open the point-and-type page in a browser",
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser window")
    args = parser.parse_args(argv)
    try:
        import uvicorn

        from api.app import app
    except ImportError:
        print("The app needs the API packages: pip install \"mapanchor[api]\"", file=sys.stderr, flush=True)
        raise SystemExit(1)
    from . import gazetteer

    if gazetteer.active_index_path() is None:
        if not gazetteer._truthy(os.environ.get("MAPANCHOR_GAZETTEER_AUTO_INSTALL", "true")):
            print("No gazetteer is installed; run: mapanchor gazetteer install --coverage europe-med",
                  file=sys.stderr, flush=True)
            raise SystemExit(1)
        print("Downloading GeoNames place names (europe-med, about 117 MB) and building the index."
              " This takes a few minutes and happens once.", flush=True)
        progress = _progress_printer()
        try:
            gazetteer.install_gazetteer(gazetteer.DEFAULT_COVERAGE, progress=progress)
        finally:
            progress.close()
        print("Place names are ready.", flush=True)
    address = f"http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.port}/"
    print(f"MapAnchor is running at {address} (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        import threading
        import webbrowser

        threading.Timer(1.0, webbrowser.open, args=(address,)).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


def _parser():
    parser = argparse.ArgumentParser(
        prog="mapanchor",
        description="Georeference historical maps from their place-name labels, using GeoNames",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("input", help="Label file (ALTO, PAGE XML, JSON, CSV) or a directory of them")
    parser.add_argument("--image", default=None,
                        help="Map image, or a directory of images matched to label files by name")
    parser.add_argument("--size", default=None, help="Image size as WIDTHxHEIGHT when no image is given")
    parser.add_argument("--input-format", choices=("auto", "alto", "page", "json", "csv"), default="auto")
    parser.add_argument("--group-by", choices=("line", "block", "none"), default="line",
                        help="How words are joined into multi-word labels")
    parser.add_argument("--out-dir", default="results", help="Directory for output files")
    parser.add_argument("--format", default="json",
                        help="Comma-separated outputs: json, geojson, gcp, worldfile, iiif, csv")
    parser.add_argument("--region", default=None,
                        help="Comma-separated country codes or bbox=minlon,minlat,maxlon,maxlat")
    parser.add_argument("--no-frame", action="store_true", help="Do not detect the map frame in the image")
    parser.add_argument("--iiif-source", default=None, help="IIIF image service or canvas URL for iiif output")
    parser.add_argument("--version", action="version", version=f"mapanchor {__version__}")
    return parser


def _base_name(path):
    name = path.name
    lowered = name.casefold()
    for suffix in LABEL_SUFFIXES:
        if lowered.endswith(suffix):
            return name[:len(name) - len(suffix)]
    return path.stem


def _label_files(input_path):
    source = Path(input_path)
    if source.is_file():
        return [(source, Path(source.name))]
    if not source.is_dir():
        raise FileNotFoundError(f"input path does not exist: {source}")
    found = sorted(path for path in source.rglob("*")
                   if path.is_file() and path.suffix.lower() in (".xml", ".json", ".csv", ".tsv"))
    return [(path, path.relative_to(source)) for path in found]


def _find_image(labels_path, relative_path, image_argument):
    from .core import IMAGE_EXTENSIONS

    if image_argument is not None:
        target = Path(image_argument)
        if target.is_file():
            return target
        if not target.is_dir():
            raise FileNotFoundError(f"image path does not exist: {target}")
        folders = [target / relative_path.parent, target]
    else:
        folders = [labels_path.parent]
    base = _base_name(labels_path).casefold()
    for folder in folders:
        if not folder.is_dir():
            continue
        for candidate in sorted(folder.iterdir()):
            if (candidate.is_file() and candidate.suffix.lower() in IMAGE_EXTENSIONS
                    and candidate.stem.casefold() == base):
                return candidate
    return None


def main():
    argv = list(sys.argv[1:])
    if argv and argv[0] == "gazetteer":
        _gazetteer(argv[1:])
        return
    if argv and argv[0] == "app":
        _app(argv[1:])
        return
    parser = _parser()
    args = parser.parse_args(argv)
    from . import core, readers, writers
    from .gazetteer import available_countries, parse_region

    formats = [part.strip().casefold() for part in args.format.split(",") if part.strip()]
    unknown = [name for name in formats if name not in writers.OUTPUT_EXTENSIONS]
    if not formats or unknown:
        parser.error(f"--format accepts {', '.join(writers.OUTPUT_EXTENSIONS)}")
    try:
        files = _label_files(args.input)
        size = readers.parse_size(args.size)
        region = parse_region(args.region, available_countries()) if args.region else None
        if args.image is not None and not Path(args.image).exists():
            raise FileNotFoundError(f"image path does not exist: {args.image}")
    except (FileNotFoundError, ValueError) as exc:
        parser.error(str(exc))
    if not files:
        parser.error(f"no label files found in {args.input}")
    output_dir = Path(args.out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    input_format = None if args.input_format == "auto" else args.input_format
    batch = len(files) > 1 or Path(args.input).is_dir()
    elapsed_maps = []
    failures = 0
    located = 0
    if batch:
        print(f"Georeferencing {len(files)} label file(s)...", flush=True)
    for index, (labels_path, relative_path) in enumerate(files, 1):
        started = time.perf_counter()

        progress = _progress_printer("GeoNames setup: ")

        try:
            image_path = _find_image(labels_path, relative_path, args.image)
            try:
                result = core.georeference_file(labels_path, image_path=image_path, size_wh=size, region=region,
                                                input_format=input_format, group_by=args.group_by,
                                                use_frame=not args.no_frame, progress=progress)
            finally:
                progress.close()
            block = result["georef"]
            found = block.get("status") == "found"
            located += int(found)
            target = (output_dir / relative_path).with_name(_base_name(relative_path))
            written = []
            for name in formats:
                output_path = target.with_name(target.name + writers.OUTPUT_EXTENSIONS[name])
                try:
                    _write_text(output_path, writers.render(result, name, iiif_source=args.iiif_source))
                    written.append(str(output_path))
                except writers.NotGeoreferenced:
                    continue
            elapsed = time.perf_counter() - started
            elapsed_maps.append(elapsed)
            eta = sum(elapsed_maps) / len(elapsed_maps) * (len(files) - index)
            summary = block.get("summary") or {}
            if found:
                state = (f"found, {summary.get('inliers')} control points, "
                         f"rms {summary.get('rms_km')} km, near {summary.get('area_label')}")
            else:
                state = f"{block.get('status')}: {block.get('reason')}"
            prefix = f"[{index}/{len(files)}] {relative_path} " if batch else ""
            suffix = f" ETA {_duration(eta)}" if batch else ""
            print(f"{prefix}{state} ({elapsed:.1f}s){suffix} -> {', '.join(written) or 'nothing written'}",
                  flush=True)
        except Exception as exc:
            failures += 1
            elapsed = time.perf_counter() - started
            average = sum(elapsed_maps) / len(elapsed_maps) if elapsed_maps else elapsed
            prefix = f"[{index}/{len(files)}] {relative_path} " if batch else ""
            suffix = f" ETA {_duration(average * (len(files) - index))}" if batch else ""
            print(f"{prefix}failed after {elapsed:.1f}s: {exc}{suffix}", file=sys.stderr, flush=True)
    if batch:
        print(f"Done: {located}/{len(files)} georeferenced, {len(files) - located - failures} not located, "
              f"{failures} errors", flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
