# Command-line interface

~~~sh
mapanchor map.alto.xml --image map.jpg --out-dir results --format json,gcp
mapanchor labels/ --image scans/ --format geojson --region CZ,AT
mapanchor names.csv --size 9000x6500 --format worldfile
~~~

The input can be one label file or a directory. Directory scans are recursive and sorted, and take .xml, .json, .csv and .tsv files. Batch runs print [i/total] progress and ETA. Outputs keep the input-relative paths.

## Options

| Option | Default | Use |
|---|---|---|
| INPUT | required | Label file or directory; see [inputs](input-formats.md) |
| -h, --help | — | Show help |
| --image PATH | same-name image beside the labels | Map image, or a directory of images matched to label files by name |
| --size WxH | from labels or image | Image size in pixels when no image is given |
| --input-format FORMAT | auto | auto, alto, page, json, or csv |
| --group-by MODE | line | How words join into multi-word labels: line, block, or none |
| --out-dir DIR | results | Output directory |
| --format FORMATS | json | Comma-separated: json, geojson, gcp, worldfile, iiif, csv |
| --region REGION | none | Comma-separated country codes or bbox=minlon,minlat,maxlon,maxlat |
| --no-frame | off | Do not detect the map frame in the image |
| --iiif-source URL | image name | IIIF image service or canvas URL written into iiif output |
| --version | — | Print the installed version |

## The image

The image is optional. With it, MapAnchor finds the printed map frame and ignores labels in the margin, such as titles and legends, and it scales label coordinates to the image if the two sizes differ. Without --image, an image with the same name as the label file in the same folder is used when present. With no image at all, every label counts as part of the map.

## Results

Each file reports found with the number of control points, the residual in kilometres and the nearest large place, or not_found with the reason. gcp, worldfile and iiif are written only for maps that were found; json, geojson and csv are always written. The exit status is 1 when a file could not be read or processed, and 0 otherwise.

See [outputs](output-formats.md) for file extensions and format behavior. mapanchor app starts the point-and-type page; see [by hand](app.md). Gazetteer commands and flags are in the [gazetteer reference](gazetteer.md).
