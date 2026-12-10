# HTTP API

~~~sh
pip install ".[api]"
uvicorn api.app:app --host 0.0.0.0 --port 8000
curl -F labels=@map.alto.xml -F image=@map.jpg "http://localhost:8000/api/v1/georef?fmt=gcp"
~~~

The request is answered when georeferencing finishes, typically within a minute for a sheet with a few thousand labels.

## Endpoints

| Method and path | Result |
|---|---|
| GET / | The point-and-type page; see [by hand](app.md) |
| GET /healthz | Liveness |
| GET /api/v1/gazetteer | Software version, active gazetteer summary, and the web page's background tile settings |
| POST /api/v1/georef?fmt=FORMAT | Georeference one map |
| POST /api/v1/labels | Parse a label file sent as the request body and return its size_wh, words and groups without georeferencing; query parameters input_format and group_by |
| GET /docs, /openapi.json | Interactive API documentation |

fmt accepts json (default), geojson, gcp, worldfile, iiif, or csv; see [outputs](output-formats.md).

## Sending labels

Send either a multipart form or the label file as the request body.

| Form field | Default | Use |
|---|---|---|
| labels | required | ALTO, PAGE XML, JSON, or CSV file; see [inputs](input-formats.md) |
| image | none | JPEG, PNG, or TIFF of the map, for frame detection and size |
| input_format | auto | alto, page, json, or csv |
| group_by | line | line, block, or none |
| size | from labels or image | WIDTHxHEIGHT in pixels |
| region | none | Country codes or bbox=minlon,minlat,maxlon,maxlat |
| frame | true | false skips frame detection |
| iiif_source | image name | IIIF image service or canvas URL for iiif output |

With a raw body, the same options except image and frame are query parameters:

~~~sh
curl -H "Content-Type: application/json" --data-binary @labels.json \
  "http://localhost:8000/api/v1/georef?region=CZ"
~~~

## Status codes

| Code | Meaning |
|---|---|
| 200 | Result in the requested format. A map that could not be located still returns 200 for json, geojson and csv, with georef.status not_found |
| 400 | Unreadable labels or image, unknown fmt, or invalid options |
| 401 | Missing or wrong X-API-Key |
| 409 | gcp, worldfile, or iiif requested for a map that was not located |
| 413 | Upload larger than MAPANCHOR_MAX_UPLOAD_BYTES |
| 503 | All workers are busy; retry after 5 seconds |

## Authentication

When MAPANCHOR_API_KEY is set, all /api/v1/* routes require it in the X-API-Key header; otherwise authentication is off. /healthz, the page at / and the documentation routes are public; the page asks for the key when it needs one.
