# FAQ

| Problem | What to do |
|---|---|
| Status is unavailable | No gazetteer is installed. Run mapanchor gazetteer install; for offline use see [installation](install.md). Check data-directory permissions. |
| Status is not_found | Too few names matched consistently. Read georef.reason and georef.summary. Try a --region hint, check that the map's area is in the gazetteer coverage, and check that label coordinates are in image pixels. |
| The map is found in the wrong place | Give a region hint. Common village names repeat across countries, and a sheet with few labels can fit more than one area. |
| Labels in the legend disturb the fit | Pass the image so the frame is detected and margin labels are ignored. |
| Multi-word names are not matched | Check --group-by; see [inputs](input-formats.md). |
| "label coordinates are in mm10" | The ALTO file is not in pixels. Pass the image or --size. |
| "image size is unknown" | CSV and bare JSON arrays carry no size. Pass the image or --size. |
| API returns 400 | Check that the labels file is valid and the options are spelled as in the [API reference](api.md). |
| API returns 409 | The map was not located, so there is no transform to export. Request fmt=json to see why. |
| API returns 503 | All workers are busy. Retry after the Retry-After interval or raise MAPANCHOR_WORKERS. |
| The first run is slow | A pip install builds the gazetteer on first use. Later runs reuse it. |
