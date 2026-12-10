import hmac
import json
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Security
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security.api_key import APIKeyHeader

from mapanchor import __version__, core, readers, writers
from mapanchor.gazetteer import active_summary, available_countries, parse_region

router = APIRouter()
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
WEB_PAGE = Path(readers.__file__).resolve().parent / "web" / "index.html"


def require_key(request: Request, key: str | None):
    expected = request.app.state.settings.api_key
    if expected and not hmac.compare_digest(str(key or "").encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


@router.get("/", include_in_schema=False)
def web_page():
    return FileResponse(WEB_PAGE, media_type="text/html", headers={"Cache-Control": "no-cache"})


@router.get("/healthz")
def healthz():
    return {"status": "ok"}


@router.get("/api/v1/gazetteer")
def gazetteer_summary(request: Request, key: str | None = Security(api_key_header)):
    require_key(request, key)
    settings = request.app.state.settings
    return {"version": __version__, "gazetteer": active_summary(),
            "tiles": {"url": settings.tile_url, "attribution": settings.tile_attribution}}


def _region(value):
    if value is None or value == "":
        return None
    if isinstance(value, dict) and set(value) == {"countries"} and isinstance(value["countries"], list):
        value = ",".join(str(code) for code in value["countries"])
    elif isinstance(value, dict) and set(value) == {"bbox"} and isinstance(value["bbox"], list):
        value = "bbox=" + ",".join(str(number) for number in value["bbox"])
    elif not isinstance(value, str):
        raise ValueError("region must be country codes or a bbox")
    return parse_region(value, available_countries())


@router.post("/api/v1/labels")
async def parse_labels(request: Request, input_format: str | None = None, group_by: str = "line",
                       key: str | None = Security(api_key_header)):
    require_key(request, key)
    try:
        text = (await request.body()).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Request body must be UTF-8") from exc
    try:
        sheet = readers.read_text(text, None if input_format in (None, "", "auto") else input_format, group_by)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {key_name: sheet.get(key_name) for key_name in ("source_format", "image_name", "size_wh", "words", "groups")}


async def _spool(upload, max_bytes, prefix):
    suffix = Path(upload.filename or "upload").suffix[:16]
    output = tempfile.NamedTemporaryFile(prefix=prefix, suffix=suffix, delete=False)
    path = Path(output.name)
    size = 0
    try:
        with output:
            while True:
                chunk = await upload.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail=f"Upload exceeds {max_bytes} bytes")
                output.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _text_field(form, name):
    value = form.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _bool_field(value, name, default):
    if value is None:
        return default
    normalized = value.casefold()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    raise HTTPException(status_code=400, detail=f"{name} must be true or false")


def _respond(result, selected_format, iiif_source):
    if selected_format == "json":
        return JSONResponse({**result, "geojson": writers.geojson(result)})
    try:
        body = writers.render(result, selected_format, iiif_source=iiif_source)
    except writers.NotGeoreferenced as exc:
        raise HTTPException(status_code=409, detail=f"Map was not georeferenced: {exc}") from exc
    return Response(body, media_type=writers.CONTENT_TYPES[selected_format])


@router.post("/api/v1/georef")
async def georeference(request: Request, fmt: str = "json", key: str | None = Security(api_key_header)):
    require_key(request, key)
    settings = request.app.state.settings
    if fmt not in writers.OUTPUT_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"fmt must be one of {', '.join(writers.OUTPUT_EXTENSIONS)}")
    content_type = request.headers.get("content-type", "").casefold()
    labels_path = None
    image_path = None
    try:
        if content_type.startswith("multipart/form-data"):
            form = await request.form(max_files=2, max_fields=20)
            labels = form.get("labels")
            if labels is None or isinstance(labels, str):
                raise HTTPException(status_code=400, detail="labels file is required")
            labels_path = await _spool(labels, settings.max_upload_bytes, "mapanchor-labels-")
            labels_name = labels.filename or "labels"
            image = form.get("image")
            if image is not None and not isinstance(image, str):
                image_path = await _spool(image, settings.max_upload_bytes, "mapanchor-image-")
                image_name = image.filename
            else:
                image_name = None
            options = {"input_format": _text_field(form, "input_format"),
                       "group_by": _text_field(form, "group_by") or "line",
                       "size": _text_field(form, "size"), "region": _text_field(form, "region"),
                       "frame": _bool_field(_text_field(form, "frame"), "frame", True),
                       "iiif_source": _text_field(form, "iiif_source")}
            try:
                text = labels_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(status_code=400, detail="labels file is not UTF-8 text") from exc
        else:
            body = await request.body()
            try:
                text = body.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(status_code=400, detail="Request body must be UTF-8") from exc
            labels_name = "labels.json" if "json" in content_type else "labels"
            image_name = None
            options = {"input_format": request.query_params.get("input_format") or None,
                       "group_by": request.query_params.get("group_by") or "line",
                       "size": request.query_params.get("size"), "region": request.query_params.get("region"),
                       "frame": True, "iiif_source": request.query_params.get("iiif_source")}
        if options["input_format"] in ("auto", ""):
            options["input_format"] = None
        try:
            sheet = readers.read_text(text, options["input_format"], options["group_by"], name=labels_name)
            size = readers.parse_size(options["size"])
            region = _region(options["region"] if options["region"] else sheet.get("region"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        sheet["region"] = None
        sheet["image_name"] = image_name or sheet.get("image_name") or labels_name
        slots = request.app.state.slots
        if not slots.acquire(blocking=False):
            raise HTTPException(status_code=503, detail="All workers are busy", headers={"Retry-After": "5"})
        try:
            result = await run_in_threadpool(core.run, sheet, image_path, size, region, options["frame"])
        except core.ImageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except readers.LabelError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            slots.release()
        return _respond(result, fmt, options["iiif_source"])
    finally:
        for path in (labels_path, image_path):
            if path is not None:
                path.unlink(missing_ok=True)
