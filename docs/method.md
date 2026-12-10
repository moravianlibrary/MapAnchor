# How it works

~~~sh
mapanchor map.alto.xml --image map.jpg --format json
~~~

MapAnchor uses no trained model. Every step is rule-based and repeatable: the same labels and gazetteer give the same result.

## Steps

1. **Read labels.** Text and pixel positions come from the [input file](input-formats.md).
2. **Find the frame.** With an image, line detection finds the printed map frame, and each label is marked map, frame, or margin. Only map labels are used, so titles, legends and publisher lines do not vote. If no frame is found, or it leaves no label inside, all labels are used.
3. **Match names.** Each label is folded to a spelling-tolerant key (diacritics, long s, doubled letters, and historical German and Czech variants such as tsch/cz/c or w/v) and looked up in the GeoNames index, first exactly and then by edit distance. A label keeps its five best candidates.
4. **Propose regions.** Without a region hint, the strongest labels vote for areas on a coarse grid and seed trial fits; up to five candidate regions are kept.
5. **Fit.** Inside each region, RANSAC searches for a transform from pixels to ground that agrees with as many labels as possible, each label using at most one candidate place. The fit is refined iteratively, mirrored or rotated solutions are rejected, and a second-order polynomial is used when the labels support it.
6. **Judge.** A fit is accepted only with at least six agreeing places that are spread across the sheet, a plausible scale, a valid footprint and low residuals. Otherwise the result is not_found with the reason.

## Reading the result

| Field | Meaning |
|---|---|
| summary.inliers | Labels that agree with the fit; these are the control points |
| summary.rms_km | Root-mean-square distance between control points and their GeoNames places |
| summary.coverage | Share of the sheet spanned by the control points |
| summary.confidence | 0 to 1, from inlier count, coverage and residual |
| summary.scale_denominator_300dpi | Map scale, assuming a 300 dpi scan |
| search | Which regions were proposed and tried, with timings |

## Limits

- The map must be roughly north-up. Rotated and mirrored fits are rejected.
- At least six place names on the sheet must be in the installed gazetteer coverage.
- Accuracy is bounded by where the cartographer put each label, typically ±1–4 km.
- Town plans and other maps whose labels are streets or buildings are not supported; GeoNames is matched on populated places, water bodies, terrain and administrative units.
- Matching is tuned for Latin-script names, with Central European historical spellings.
