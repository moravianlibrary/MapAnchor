# Docker

~~~sh
docker compose build mapanchor
docker compose up -d mapanchor
curl -F labels=@map.alto.xml http://localhost:8000/api/v1/georef
~~~

Open http://localhost:8000/ for the [point-and-type page](app.md). Compose builds the europe-med image and stores writable data in the mapanchor_data volume. The image includes its gazetteer and can georeference offline.

## Select coverage

The default is europe-med. Build the world image for wider coverage:

~~~sh
docker build --build-arg MAPANCHOR_COVERAGE=world -t mapanchor:world .
~~~

Build arguments are MAPANCHOR_COVERAGE and MAPANCHOR_GEONAMES_URL; the latter selects the GeoNames download base URL. The image keeps its built-in gazetteer read-only and writes user-installed gazetteers under /data. An installed user gazetteer takes priority. The world build downloads about 422 MB of GeoNames data and creates an index of about 2.5 GB.

The command-line tool is in the image too:

~~~sh
docker run --rm -v "$PWD:/work" mapanchor:europe-med mapanchor /work/map.alto.xml --out-dir /work/results
~~~

Set the API key through the container environment. See [configuration](configuration.md), [HTTP API](api.md), and [gazetteer management](gazetteer.md).
