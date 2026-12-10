# Inputs

~~~sh
mapanchor labels.json --format gcp
~~~

MapAnchor needs each label's text and where it sits on the image, in pixels with the origin at the upper left. The format is detected from the file; set --input-format to override.

| Format | What is read |
|---|---|
| ALTO XML | Each String with CONTENT becomes a label, positioned by its Shape polygon or HPOS, VPOS, WIDTH, HEIGHT. WC is the confidence. Page WIDTH and HEIGHT give the size. |
| PAGE XML | Each Word, or each TextLine that has no words, with its Coords and TextEquiv. imageWidth and imageHeight give the size. |
| JSON | An object with size_wh and words, or a bare array of words; see below. |
| CSV | A header row with text and coordinates; see below. Needs --size or an image. |

## Multi-word names

A name such as Nové Město is matched as one label when its words are grouped. By default the words of one text line form a group; --group-by block uses the ALTO TextBlock or PAGE TextRegion instead, and --group-by none matches every word alone. Lines of more than four words are not grouped, because they are rarely a single place name.

## JSON

~~~json
{"size_wh": [9000, 6500],
 "words": [
   {"text": "Brünn", "polygon": [[4100, 2200], [4390, 2210], [4388, 2262], [4098, 2252]], "confidence": 0.93},
   {"text": "Olmütz", "bbox": [6020, 1480, 6300, 1530]},
   {"text": "Znaim", "x": 2950, "y": 3900}]}
~~~

| Field | Use |
|---|---|
| size_wh, or image_width and image_height | Image size in pixels; may be omitted when --size or an image is given |
| words, or labels | Array of labels |
| word text | Required |
| word polygon, bbox, or x and y | One is required: at least three points, or [x0, y0, x1, y1], or a single point |
| word id, confidence, zone | Optional; confidence is 0 to 1, zone is map, frame, margin, or unknown |
| groups | Optional array of {"words": [ids]} joining words into multi-word names |
| region | Optional region hint, as on the command line |

## CSV

~~~text
text,x,y
Brünn,4245,2231
Olmütz,6160,1505
~~~

Columns are separated by commas, semicolons or tabs. Coordinates are x and y for a point, x, y, width and height for a box, or x0, y0, x1 and y1. Optional columns are confidence and group; rows with the same group value form one multi-word name.

## Size, units and scaling

When an image or --size is given and differs from the size stated in the labels, label coordinates are scaled to it, and all output coordinates refer to that image. ALTO files measured in mm10 or inch1200 need an image or --size for this reason. Labels without a stated confidence get 0.9.

XML with a DOCTYPE or entity declarations is rejected. At most 250,000 labels are read from one file.
