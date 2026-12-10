from __future__ import annotations
import math
import random
import re
import time
import unicodedata
import numpy as np
from rapidfuzz.distance import Levenshtein
from .gazetteer import CENTRAL_EUROPE_COUNTRIES, EARTH_RADIUS_M, GEOREF_VERSION, MIN_INLIERS, MIN_NAME_LENGTH, RANSAC_TRIALS, STOP_NAMES, TOP_K, Gazetteer, available_countries, parse_region

PROPOSAL_LABEL_LIMIT = 48
REFINEMENT_ROUNDS = 8
INLIER_THRESHOLD_PX = 40.0
INLIER_THRESHOLD_MAX_M = 15000.0
COMPLETION_MARGIN = 0.1
EXTRAPOLATION_SLOPE = 0.2
EXTRAPOLATION_MIN_SCORE = 1.0
EXTRAPOLATION_MIN_INLIERS = 40
LABEL_END_MIN_MPP = 100.0
PROPOSAL_VOTE_LABELS = 32
PROPOSAL_CANDIDATE_LIMIT = 15
PROPOSAL_RANSAC_TRIALS = 500
PROPOSAL_HYPOTHESIS_LIMIT = 3
PROPOSAL_LIMIT = 5
PROPOSAL_GRID_DEGREES = 2.0
PROPOSAL_FOOTPRINT_EXPANSION = 2.0
PROPOSAL_MIN_WINDOW_KM = 100.0
PROPOSAL_MAX_WINDOW_KM = 800.0
PROPOSAL_FIT_WINDOW_MAX_KM = 1500.0
PROPOSAL_VOTE_MARGIN_KM = 180.0
PROPOSAL_CENTRAL_REGION_BOUNDS = (8.0, 44.0, 25.0, 56.0)
PROPOSAL_IBERIA_REGION_BOUNDS = (-12.0, 34.0, 5.0, 45.0)
PROPOSAL_EARLY_EXIT_INLIERS = 10
PROPOSAL_EARLY_EXIT_CONFIDENCE = 0.65
PROPOSAL_COUNTRY_EARLY_EXIT_INLIERS = 20
PROPOSAL_COUNTRY_EARLY_EXIT_CONFIDENCE = 0.3

def _ascii_fold(value: str) -> str:
    value = value.replace('ſ', 's').replace('ß', 'ss').replace('ẞ', 'ss')
    return ''.join((ch for ch in unicodedata.normalize('NFKD', value.casefold()) if not unicodedata.combining(ch)))

def normalize_forms(value: str) -> tuple[str, ...]:
    base = re.sub('[^a-z0-9]+', '', _ascii_fold(str(value)))
    if not base:
        return ()
    historical = base
    for old, new in (('teutsch', 'deutsch'), ('tsch', 'c'), ('cz', 'c'), ('tz', 'c'), ('sch', 's'), ('ie', 'i'), ('w', 'v'), ('y', 'i'), ('ck', 'k'), ('ph', 'f')):
        historical = historical.replace(old, new)
    collapsed = re.sub('(.)\\1+', '\\1', historical)
    forms = {base, historical, collapsed}
    if len(base) > 1:
        forms.add(re.sub('(.)\\1+', '\\1', base))
    return tuple(sorted((form for form in forms if len(form) >= MIN_NAME_LENGTH)))

class NameMatcher:

    def __init__(self, gazetteer):
        self.gazetteer = gazetteer
        self.cache: dict[tuple[str, float], list[dict]] = {}

    def match(self, text: str, confidence: float=1.0, top_k: int=TOP_K) -> list[dict]:
        cleaned = str(text or '').strip().strip('.·,;:!?()[]{}')
        forms = normalize_forms(cleaned)
        if not forms or max(map(len, forms)) < MIN_NAME_LENGTH or (not re.search('[A-Za-zÀ-ž]', cleaned)):
            return []
        if all((ch.isdigit() for ch in cleaned if ch.isalnum())):
            return []
        best_form = max(forms, key=len)
        if best_form in STOP_NAMES:
            return []
        conf = min(1.0, max(0.0, float(confidence)))
        cache_key = (''.join(forms), round(conf, 2))
        if cache_key in self.cache:
            return [dict(row) for row in self.cache[cache_key][:top_k]]
        exact = self.gazetteer.exact_aliases(forms)
        possible = list(exact)
        if len(possible) < top_k * 3:
            key_rows = self.gazetteer.fuzzy_keys(forms)
            max_len = max(map(len, forms))
            matched_keys = []
            key_similarity = {}
            for key, overlap in key_rows:
                if key in forms:
                    key_similarity[key] = 1.0
                    matched_keys.append(key)
                    continue
                if abs(len(key) - max_len) > max(1, math.ceil(0.22 * max_len)):
                    continue
                limit = max(1, math.ceil(0.22 * max(len(key), max_len)))
                distance = min((Levenshtein.distance(form, key, score_cutoff=limit) for form in forms), default=limit + 1)
                similarity = 1.0 - distance / max(len(key), max_len)
                if distance <= limit and similarity >= (0.72 if max_len >= 7 else 0.78):
                    key_similarity[key] = similarity
                    matched_keys.append(key)
            possible += self.gazetteer.places_for_keys(matched_keys)
        best_by_id = {}
        for row in possible:
            key = row.get('matched_key', '')
            sim = 1.0 if key in forms else key_similarity.get(key, 0.0)
            if sim <= 0:
                continue
            feature_weight = float(row['weight'])
            score = sim * (0.62 + 0.38 * conf) * feature_weight
            candidate = {'id': str(row['id']), 'name': row['name'], 'matched_name': row['alias'], 'lat': float(row['lat']), 'lon': float(row['lon']), 'country': row.get('country'), 'feature_class': row['feature_class'], 'feature_code': row['feature_code'], 'population': int(row['population']), 'similarity': round(sim, 4), 'score': round(score, 5)}
            old = best_by_id.get(candidate['id'])
            if old is None or candidate['score'] > old['score']:
                best_by_id[candidate['id']] = candidate
        found = sorted(best_by_id.values(), key=lambda r: (-r['score'], -r['population'], r['name']))[:top_k]
        self.cache[cache_key] = found
        return [dict(row) for row in found]

def _polygon_centroid(poly):
    points = np.asarray(poly, dtype=np.float64)
    if points.ndim != 2 or points.shape[0] < 3:
        return points.mean(axis=0) if len(points) else np.array([0.0, 0.0])
    x, y = (points[:, 0], points[:, 1])
    cross = x * np.roll(y, -1) - np.roll(x, -1) * y
    area6 = 3.0 * cross.sum()
    if abs(area6) < 1e-08:
        return points.mean(axis=0)
    return np.array([((x + np.roll(x, -1)) * cross).sum() / area6, ((y + np.roll(y, -1)) * cross).sum() / area6])

def _label_anchors(poly, x, y):
    points = np.asarray(poly, dtype=np.float64)
    if points.ndim != 2 or points.shape[0] < 2:
        return [[float(x), float(y)]]
    center = points.mean(axis=0)
    axis = np.linalg.svd(points - center, full_matrices=False)[2][0]
    projection = (points - center) @ axis
    first = center + axis * projection.min()
    last = center + axis * projection.max()
    return [[float(x), float(y)], [float(first[0]), float(first[1])], [float(last[0]), float(last[1])]]

def _observations(result: dict, matcher: NameMatcher):
    groups_by_word = {}
    observations = []
    for group in result.get('groups', []):
        word_ids = list(group.get('words') or [])
        if len(word_ids) < 2 or group.get('zone') != 'map':
            continue
        for word_id in word_ids:
            groups_by_word[word_id] = group
        text = str(group.get('text') or '').strip()
        candidates = matcher.match(text, group.get('confidence', 0.5))
        if not candidates:
            continue
        x, y = _polygon_centroid(group.get('polygon') or [])
        observations.append({'kind': 'group', 'id': group['id'], 'group_id': group.get('group_id'), 'word_ids': word_ids, 'text': text, 'x': float(x), 'y': float(y), 'anchors': _label_anchors(group.get('polygon') or [], x, y), 'confidence': float(group.get('confidence', 0.5)), 'candidates': candidates})
    for word in result.get('words', []):
        group = groups_by_word.get(word['id'])
        if group:
            continue
        if word.get('zone') != 'map':
            continue
        candidates = matcher.match(word.get('text', ''), word.get('confidence', 0.5))
        if not candidates:
            continue
        x, y = _polygon_centroid(word.get('polygon') or [])
        observations.append({'kind': 'word', 'id': word['id'], 'group_id': word.get('group_id'), 'word_ids': [word['id']], 'text': str(word.get('text') or ''), 'x': float(x), 'y': float(y), 'anchors': _label_anchors(word.get('polygon') or [], x, y), 'confidence': float(word.get('confidence', 0.5)), 'candidates': candidates})
    return observations

def _mercator(lon: float, lat: float):
    lat = min(85.05112878, max(-85.05112878, lat))
    return np.array([EARTH_RADIUS_M * math.radians(lon), EARTH_RADIUS_M * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))])

def _local_xy(lon: float, lat: float, lon0: float, lat0: float):
    return np.array([EARTH_RADIUS_M * math.cos(math.radians(lat0)) * math.radians(lon - lon0), EARTH_RADIUS_M * math.radians(lat - lat0)])

def _local_geo(x: float, y: float, lon0: float, lat0: float):
    cos_lat = max(0.05, math.cos(math.radians(lat0)))
    lon = lon0 + math.degrees(x / (EARTH_RADIUS_M * cos_lat))
    lat = lat0 + math.degrees(y / EARTH_RADIUS_M)
    return [lon, lat]

def _basis(xy: np.ndarray, width: int, height: int, order: int):
    u = xy[:, 0] / max(width, 1)
    v = xy[:, 1] / max(height, 1)
    if order == 1:
        return np.column_stack((np.ones(len(xy)), u, v))
    return np.column_stack((np.ones(len(xy)), u, v, u * u, u * v, v * v))

def _fit(points: np.ndarray, targets: np.ndarray, width: int, height: int, order=1, weights=None):
    design = _basis(points, width, height, order)
    if weights is not None:
        sw = np.sqrt(np.asarray(weights, dtype=np.float64))[:, None]
        design = design * sw
        targets = targets * sw
    coeff, *_ = np.linalg.lstsq(design, targets, rcond=None)
    return coeff

def _predict(coeff: np.ndarray, xy: np.ndarray, width: int, height: int, order: int):
    return _basis(np.asarray(xy, dtype=np.float64).reshape(-1, 2), width, height, order) @ coeff

def _orientation_ok(coeff: np.ndarray, width: int, height: int):
    east_x, north_x = coeff[1]
    east_y, north_y = coeff[2]
    det = east_x * north_y - east_y * north_x
    sx, sy = (math.hypot(east_x, north_x), math.hypot(east_y, north_y))
    if not sx or not sy or det >= 0 or (east_x <= 0) or (north_y >= 0):
        return False
    if east_x / sx < 0.5 or -north_y / sy < 0.5:
        return False
    mpp_x, mpp_y = (sx / max(width, 1), sy / max(height, 1))
    ratio = mpp_x / max(mpp_y, 1e-09)
    return 0.33 <= ratio <= 3.0 and 0.15 <= (mpp_x + mpp_y) / 2 <= 500

def _assign(points, observations, coeff, width, height, threshold, candidate_targets=None, candidate_scores=None):
    projected = _predict(coeff, points, width, height, 1)
    if candidate_targets is None:
        max_candidates = max((len(o['candidates']) for o in observations))
        candidate_targets = np.full((len(observations), max_candidates, 2), np.nan, dtype=np.float64)
        candidate_scores = np.zeros((len(observations), max_candidates), dtype=np.float64)
        for i, obs in enumerate(observations):
            for j, candidate in enumerate(obs['candidates']):
                candidate_targets[i, j] = _mercator(candidate['lon'], candidate['lat'])
                candidate_scores[i, j] = candidate['score']
    residuals = np.linalg.norm(candidate_targets - projected[:, None, :], axis=2)
    residuals[~np.isfinite(candidate_targets[:, :, 0])] = np.inf
    adjusted = residuals / np.maximum(0.55, candidate_scores)
    best_indices = adjusted.argmin(axis=1)
    assigned = []
    for i, candidate_index in enumerate(best_indices):
        residual = float(residuals[i, candidate_index])
        if residual <= threshold:
            assigned.append((i, observations[i]['candidates'][int(candidate_index)], residual))
    return assigned

def _inlier_spread(points, indices, width, height):
    selected = points[indices]
    if len(selected) < 3:
        return (0.0, 0.0, 0.0)
    dx = float(selected[:, 0].max() - selected[:, 0].min()) / max(width, 1)
    dy = float(selected[:, 1].max() - selected[:, 1].min()) / max(height, 1)
    hull = cv2_convex_hull_area(selected) / max(width * height, 1)
    return (dx, dy, hull)

def _inlier_threshold(coeff, width, height, order=1):
    corners = np.asarray([[0.0, 0.0], [width, 0.0], [width, height], [0.0, height]])
    projected = _predict(coeff, corners, width, height, order)
    horizontal = (np.linalg.norm(projected[1] - projected[0]) +
                  np.linalg.norm(projected[2] - projected[3])) / 2.0
    vertical = (np.linalg.norm(projected[3] - projected[0]) +
                np.linalg.norm(projected[2] - projected[1])) / 2.0
    diagonal = math.hypot(horizontal, vertical)
    mpp = (horizontal / max(width, 1) + vertical / max(height, 1)) / 2.0
    return max(1500.0, min(7500.0, diagonal * 0.025),
               min(INLIER_THRESHOLD_MAX_M, mpp * INLIER_THRESHOLD_PX))

def cv2_convex_hull_area(points):
    points = sorted(set(map(tuple, np.asarray(points, dtype=np.float64).tolist())))
    if len(points) < 3:
        return 0.0

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower = []
    for point in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper = []
    for point in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    hull = lower[:-1] + upper[:-1]
    return abs(sum((hull[i][0] * hull[(i + 1) % len(hull)][1] - hull[(i + 1) % len(hull)][0] * hull[i][1] for i in range(len(hull))))) / 2

def _ransac(observations, width, height, seed=0, trials=RANSAC_TRIALS):
    points = np.asarray([[o['x'], o['y']] for o in observations], dtype=np.float64)
    if len(observations) < 3:
        return (None, 'too few matching place names')
    rng = random.Random(seed)
    best = None
    max_candidates = max((len(o['candidates']) for o in observations))
    target_cache = np.full((len(observations), max_candidates, 2), np.nan, dtype=np.float64)
    candidate_scores = np.zeros((len(observations), max_candidates), dtype=np.float64)
    for i, obs in enumerate(observations):
        for j, candidate in enumerate(obs['candidates']):
            target_cache[i, j] = _mercator(candidate['lon'], candidate['lat'])
            candidate_scores[i, j] = candidate['score']
    target_trials = trials
    for trial in range(trials):
        if trial >= target_trials and trial >= 1000:
            break
        indices = rng.sample(range(len(observations)), 3)
        src = points[indices]
        if abs(np.linalg.det(np.column_stack((src[1] - src[0], src[2] - src[0])))) < width * height * 0.0002:
            continue
        targets = np.asarray([target_cache[i, rng.randrange(len(observations[i]['candidates']))] for i in indices])
        try:
            coeff = _fit(src, targets, width, height, order=1)
        except np.linalg.LinAlgError:
            continue
        if not _orientation_ok(coeff, width, height):
            continue
        threshold = _inlier_threshold(coeff, width, height)
        assigned = _assign(points, observations, coeff, width, height, threshold, target_cache, candidate_scores)
        if len(assigned) < 3:
            continue
        if best is not None and len(assigned) < len(best[2]):
            continue
        inlier_ix = [row[0] for row in assigned]
        spread = _inlier_spread(points, inlier_ix, width, height)
        if spread[2] < 0.04 or min(spread[0], spread[1]) < 0.12:
            continue
        residuals = np.asarray([row[2] for row in assigned])
        score = sum((max(0.2, observations[i]['confidence']) * max(0.2, c['score']) for i, c, _ in assigned))
        rms = float(np.sqrt(np.mean(residuals ** 2)))
        rank = (score, len(assigned), -rms, spread[2])
        if best is None or rank > best[0]:
            best = (rank, coeff, assigned, threshold, spread)
            ratio = len(assigned) / max(len(observations), 1)
            success = ratio ** 3
            if success > 0:
                needed = math.ceil(math.log(0.01) / math.log(max(1e-12, 1 - success)))
                target_trials = max(1000, min(target_trials, needed * 2))
    if best is None:
        return (None, 'no consistent, correctly oriented transform was found')
    _rank, coeff, assigned, threshold, _spread = best
    for _ in range(4):
        indices = [row[0] for row in assigned]
        targets = np.asarray([_mercator(row[1]['lon'], row[1]['lat']) for row in assigned])
        weights = [max(0.2, observations[i]['confidence']) * max(0.2, c['score']) for i, c, _ in assigned]
        coeff = _fit(points[indices], targets, width, height, 1, weights)
        if not _orientation_ok(coeff, width, height):
            return (None, 'the fitted transform is mirrored or rotated')
        assigned = _assign(points, observations, coeff, width, height, threshold, target_cache, candidate_scores)
    return ({'points': points, 'assigned': assigned, 'threshold': threshold, 'coeff': coeff}, None)

def _projected_refinement(fit, observations, width, height):
    assigned = fit['assigned']
    indices = [r[0] for r in assigned]
    candidates = [r[1] for r in assigned]
    lon0 = math.degrees(math.atan2(sum((math.sin(math.radians(c['lon'])) for c in candidates)), sum((math.cos(math.radians(c['lon'])) for c in candidates))))
    lat0 = float(np.mean([c['lat'] for c in candidates]))
    targets = np.asarray([_local_xy(c['lon'], c['lat'], lon0, lat0) for c in candidates])
    points = fit['points'][indices]
    weights = [max(0.2, observations[i]['confidence']) * max(0.2, c['score']) for i, c in zip(indices, candidates)]
    affine = _fit(points, targets, width, height, 1, weights)
    predicted = _predict(affine, points, width, height, 1)
    residuals = np.linalg.norm(predicted - targets, axis=1)
    order, coeff = (1, affine)
    if len(points) >= 10:
        quadratic = _fit(points, targets, width, height, 2, weights)
        qpred = _predict(quadratic, points, width, height, 2)
        qrms = float(np.sqrt(np.mean(np.sum((qpred - targets) ** 2, axis=1))))
        arms = float(np.sqrt(np.mean(np.sum((predicted - targets) ** 2, axis=1))))
        if qrms < arms * 0.78 and _quadratic_is_safe(quadratic, width, height, lon0, lat0):
            order, coeff, residuals = (2, quadratic, np.linalg.norm(qpred - targets, axis=1))
    return {'order': order, 'coeff': coeff, 'lon0': lon0, 'lat0': lat0, 'indices': indices, 'candidates': candidates, 'residuals': residuals, 'weights': weights, 'points': points}

def _model_mpp(refined, width, height):
    corners = _predict(refined['coeff'], np.asarray([[0.0, 0.0], [width, 0.0], [0.0, height]]),
                       width, height, refined['order'])
    return (np.linalg.norm(corners[1] - corners[0]) / max(width, 1) +
            np.linalg.norm(corners[2] - corners[0]) / max(height, 1)) / 2.0

def _local_assign(refined, observations, width, height, threshold, anchor_points=None):
    mpp = _model_mpp(refined, width, height)
    ends = mpp >= LABEL_END_MIN_MPP
    rows = [(i, anchor) for i, obs in enumerate(observations)
            for anchor in ((obs.get('anchors') or [[obs['x'], obs['y']]]) if ends
                           else [[obs['x'], obs['y']]])]
    points = np.asarray([anchor for _i, anchor in rows], dtype=np.float64)
    owners = np.asarray([i for i, _anchor in rows])
    predicted = _predict(refined['coeff'], points, width, height, refined['order'])
    max_candidates = max(len(o['candidates']) for o in observations)
    lon = np.full((len(observations), max_candidates), np.nan)
    lat = np.full((len(observations), max_candidates), np.nan)
    scores = np.zeros((len(observations), max_candidates))
    for i, obs in enumerate(observations):
        for j, candidate in enumerate(obs['candidates']):
            lon[i, j], lat[i, j], scores[i, j] = candidate['lon'], candidate['lat'], candidate['score']
    lon0, lat0 = refined['lon0'], refined['lat0']
    target_x = EARTH_RADIUS_M * math.cos(math.radians(lat0)) * np.radians(lon[owners] - lon0)
    target_y = EARTH_RADIUS_M * np.radians(lat[owners] - lat0)
    residuals = np.hypot(target_x - predicted[:, None, 0], target_y - predicted[:, None, 1])
    residuals[~np.isfinite(residuals)] = np.inf
    limits = np.full(residuals.shape, float(threshold))
    if anchor_points is not None and len(anchor_points) >= EXTRAPOLATION_MIN_INLIERS:
        distance = np.min(np.linalg.norm(points[:, None, :] - np.asarray(anchor_points)[None, :, :],
                                         axis=2), axis=1) * mpp
        limits = limits + np.where(scores[owners] >= EXTRAPOLATION_MIN_SCORE,
                                   EXTRAPOLATION_SLOPE * distance[:, None], 0.0)
    adjusted = np.where(residuals <= limits, residuals / np.maximum(0.55, scores[owners]), np.inf)
    best = {}
    for row, j in enumerate(adjusted.argmin(axis=1)):
        value = adjusted[row, j]
        i = int(owners[row])
        if np.isfinite(value) and (i not in best or value < best[i][0]):
            best[i] = (value, row, int(j))
    assigned = []
    used = {}
    for i in sorted(best):
        _value, row, j = best[i]
        assigned.append((i, observations[i]['candidates'][j], float(residuals[row, j])))
        used[i] = points[row]
    return assigned, used

def _anchored_points(fit, used):
    points = np.array(fit['points'], dtype=np.float64)
    for i, point in used.items():
        points[i] = point
    return points

def _iterative_refinement(fit, observations, width, height):
    refined = _projected_refinement(fit, observations, width, height)
    current = [(i, c['id']) for i, c in zip(refined['indices'], refined['candidates'])]
    for _ in range(REFINEMENT_ROUNDS):
        threshold = _inlier_threshold(refined['coeff'], width, height, refined['order'])
        assigned, used = _local_assign(refined, observations, width, height, threshold,
                                       refined['points'])
        proposed = [(i, c['id']) for i, c, _ in assigned]
        if len(assigned) < 3 or proposed == current:
            break
        candidate = _projected_refinement(dict(fit, assigned=assigned, points=_anchored_points(fit, used)),
                                          observations, width, height)
        if candidate['order'] == 1 and not _orientation_ok(candidate['coeff'], width, height):
            break
        if len(candidate['indices']) < len(refined['indices']):
            break
        refined, current = candidate, proposed
    return refined

def _quadratic_is_safe(coeff, width, height, lon0, lat0):
    points = np.asarray([[x * width, y * height] for x, y in ((0, 0), (1, 0), (1, 1), (0, 1), (0.5, 0.5), (0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5))])
    world = _predict(coeff, points, width, height, 2)
    geo = [_local_geo(x, y, lon0, lat0) for x, y in world]
    if any((not (-180 <= lon <= 180 and -85 <= lat <= 85) for lon, lat in geo)):
        return False
    corners = np.asarray([geo[i] for i in (0, 1, 2, 3)])
    signed = sum((corners[i, 0] * corners[(i + 1) % 4, 1] - corners[(i + 1) % 4, 0] * corners[i, 1] for i in range(4)))
    return signed < 0 and abs(signed) > 1e-08

def _fit_quality(refined, observations, width, height):
    points = np.asarray([[o['x'], o['y']] for o in observations], dtype=np.float64)
    candidates = refined['candidates']
    model = _predict(refined['coeff'], refined['points'], width, height, refined['order'])
    targets = np.asarray([_local_xy(c['lon'], c['lat'], refined['lon0'], refined['lat0']) for c in candidates])
    residuals = np.linalg.norm(model - targets, axis=1)
    threshold = _inlier_threshold(refined['coeff'], width, height, refined['order'])
    limits = np.full(len(residuals), threshold)
    if len(residuals) >= EXTRAPOLATION_MIN_INLIERS:
        anchors = np.asarray(refined['points'], dtype=np.float64)
        gaps = np.linalg.norm(anchors[:, None, :] - anchors[None, :, :], axis=2)
        np.fill_diagonal(gaps, np.inf)
        mpp = _model_mpp(refined, width, height)
        strong = np.asarray([c['score'] >= EXTRAPOLATION_MIN_SCORE for c in candidates])
        limits = limits + np.where(strong, EXTRAPOLATION_SLOPE * gaps.min(axis=1) * mpp, 0.0)
    keep = residuals <= limits
    return (points, keep, residuals, threshold)

def _model_dict(refined, width, height):
    return {'order': refined['order'], 'width': int(width), 'height': int(height), 'lon0': float(refined['lon0']), 'lat0': float(refined['lat0']), 'easting': [float(x) for x in refined['coeff'][:, 0]], 'northing': [float(x) for x in refined['coeff'][:, 1]]}

def _polygon_for_result(result, width, height):
    frame = result.get('frame') or {}
    poly = frame.get('polygon') if frame.get('status') not in (None, 'none') else None
    if poly and len(poly) >= 3:
        return [[float(x), float(y)] for x, y in poly]
    return [[0.0, 0.0], [width, 0.0], [width, height], [0.0, height]]

def pixel_to_geo(georef_or_result: dict, x: float, y: float) -> list[float] | None:
    geo = georef_or_result.get('georef', georef_or_result)
    model = geo.get('transform')
    if not model:
        return None
    point = np.asarray([[float(x), float(y)]], dtype=np.float64)
    coeff = np.column_stack((model['easting'], model['northing']))
    world = _predict(coeff, point, model['width'], model['height'], model['order'])[0]
    return _local_geo(float(world[0]), float(world[1]), model['lon0'], model['lat0'])

def geo_to_pixel(georef_or_result: dict, lon: float, lat: float) -> list[float] | None:
    geo = georef_or_result.get('georef', georef_or_result)
    model = geo.get('transform')
    if not model:
        return None
    target = _local_xy(float(lon), float(lat), model['lon0'], model['lat0'])
    coeff = np.column_stack((model['easting'], model['northing']))
    width, height, order = (model['width'], model['height'], model['order'])
    point = np.array([width / 2, height / 2], dtype=np.float64)
    for _ in range(20):
        prediction = _predict(coeff, point[None, :], width, height, order)[0]
        error = prediction - target
        if float(np.linalg.norm(error)) < 0.01:
            break
        eps = 0.1
        dx = (_predict(coeff, (point + [eps, 0])[None, :], width, height, order)[0] - prediction) / eps
        dy = (_predict(coeff, (point + [0, eps])[None, :], width, height, order)[0] - prediction) / eps
        jac = np.column_stack((dx, dy))
        try:
            step = np.linalg.solve(jac, error)
        except np.linalg.LinAlgError:
            return None
        point -= step
        if not np.all(np.isfinite(point)) or np.linalg.norm(step) > max(width, height) * 2:
            return None
    return [float(point[0]), float(point[1])]

def _proposal_labels(result):
    grouped = set()
    labels = []
    words = {word.get("id"): word for word in result.get("words") or []}
    for group in result.get("groups") or []:
        ids = list(group.get("words") or [])
        if len(ids) < 2 or group.get("zone", "map") != "map":
            continue
        grouped.update(ids)
        if len(re.findall(r"[A-Za-zÀ-ž0-9]+", str(group.get("text") or ""))) <= 2:
            labels.append((group.get("text", ""), group.get("confidence", 0.5),
                           group.get("polygon") or [], ids, "group", group.get("id"),
                           group.get("group_id")))
        else:
            for word_id in ids:
                word = words.get(word_id)
                if not word or word.get("zone", "map") != "map":
                    continue
                labels.append((word.get("text", ""), word.get("confidence", 0.5),
                               word.get("polygon") or [], [word_id], "word", word_id,
                               word.get("group_id")))
    for word in result.get("words") or []:
        if word.get("id") in grouped or word.get("zone", "map") != "map":
            continue
        labels.append((word.get("text", ""), word.get("confidence", 0.5),
                       word.get("polygon") or [], [word.get("id")], "word", word.get("id"),
                       word.get("group_id")))
    unique = {}
    for text, confidence, polygon, word_ids, kind, item_id, group_id in labels:
        forms = normalize_forms(str(text))
        if not forms:
            continue
        try:
            confidence = min(1.0, max(0.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.0
        length = max(map(len, forms))
        if length < MIN_NAME_LENGTH:
            continue
        key = tuple(forms)
        row = {"text": str(text), "confidence": confidence, "length": length,
               "polygon": polygon, "word_ids": word_ids, "kind": kind, "id": item_id,
               "group_id": group_id, "forms": forms,
               "selection_score": confidence * math.sqrt(length)}
        previous = unique.get(key)
        if previous is None or row["selection_score"] > previous["selection_score"]:
            unique[key] = row
    return sorted(unique.values(), key=lambda row: (-row["selection_score"], -row["length"],
                                                     row["text"]))[:PROPOSAL_LABEL_LIMIT]


def _bounded_bbox(lon, lat, width_m, height_m, margin_m=0.0,
                  max_window_km=PROPOSAL_MAX_WINDOW_KM):
    lon = (float(lon) + 180.0) % 360.0 - 180.0
    lat = min(89.0, max(-89.0, float(lat)))
    width_m = min(max_window_km * 1000.0,
                  max(PROPOSAL_MIN_WINDOW_KM * 1000.0, float(width_m) + 2.0 * margin_m))
    height_m = min(max_window_km * 1000.0,
                   max(PROPOSAL_MIN_WINDOW_KM * 1000.0, float(height_m) + 2.0 * margin_m))
    half_height = math.degrees(height_m / (2.0 * EARTH_RADIUS_M))
    half_width = math.degrees(width_m / (2.0 * EARTH_RADIUS_M *
                                         max(0.05, math.cos(math.radians(lat)))))
    west = max(-180.0, float(lon) - half_width)
    east = min(180.0, float(lon) + half_width)
    south = max(-90.0, lat - half_height)
    north = min(90.0, lat + half_height)
    return [west, south, east, north]


def _proposal_observations(labels, gazetteer):
    matcher = NameMatcher(gazetteer)
    observations = []
    for label in labels:
        candidates = matcher.match(label["text"], label["confidence"],
                                   top_k=PROPOSAL_CANDIDATE_LIMIT)
        if not candidates:
            continue
        x, y = _polygon_centroid(label["polygon"] or [])
        row = {"kind": label["kind"], "id": label["id"], "group_id": label["group_id"],
               "word_ids": label["word_ids"], "text": label["text"], "x": float(x),
               "y": float(y), "confidence": label["confidence"], "candidates": candidates}
        row["label_length"] = label["length"]
        row["rarity"] = 1.0 / math.sqrt(max(1, len(candidates)))
        observations.append(row)
    observations.sort(key=lambda row: (-row["confidence"] * math.sqrt(row["label_length"]) * row["rarity"],
                                       row["text"]))
    return observations


def _vote_proposals(observations, cell_size=PROPOSAL_GRID_DEGREES):
    votes = {}
    for observation in observations[:PROPOSAL_VOTE_LABELS]:
        label_cells = {}
        for candidate in observation["candidates"]:
            cell = (math.floor((float(candidate["lon"]) + 180.0) / cell_size),
                    math.floor((float(candidate["lat"]) + 90.0) / cell_size))
            label_cells[cell] = max(label_cells.get(cell, 0.0), float(candidate["similarity"]))
        if not label_cells:
            continue
        rarity = 1.0 / math.sqrt(max(1, len(observation["candidates"])))
        share = observation["confidence"] * rarity / len(label_cells)
        for cell, similarity in label_cells.items():
            votes[cell] = votes.get(cell, 0.0) + share * similarity
    if not votes:
        return []
    ranked = sorted(votes.items(), key=lambda item: (-item[1], item[0]))
    selected = [cell for cell, _score in ranked[:PROPOSAL_LIMIT * 6]]
    remaining = set(selected)
    clusters = []
    while remaining:
        seed = min(remaining, key=lambda cell: (-votes[cell], cell))
        cluster = {cell for cell in remaining
                   if abs(cell[0] - seed[0]) <= 1 and abs(cell[1] - seed[1]) <= 1}
        remaining.difference_update(cluster)
        clusters.append(cluster)
    proposals = []
    for cluster in clusters:
        west = min(-180.0 + cell[0] * cell_size for cell in cluster)
        east = max(-180.0 + (cell[0] + 1) * cell_size for cell in cluster)
        south = min(-90.0 + cell[1] * cell_size for cell in cluster)
        north = max(-90.0 + (cell[1] + 1) * cell_size for cell in cluster)
        lon = (west + east) / 2.0
        lat = (south + north) / 2.0
        width_m = EARTH_RADIUS_M * math.cos(math.radians(lat)) * math.radians(east - west)
        height_m = EARTH_RADIUS_M * math.radians(north - south)
        score = sum(votes[cell] for cell in cluster)
        proposals.append({"box": _bounded_bbox(lon, lat, width_m, height_m,
                                                PROPOSAL_VOTE_MARGIN_KM * 1000.0),
                          "source": "fuzzy-votes", "score": float(score)})
    return sorted(proposals, key=lambda item: (-item["score"], item["box"]))


def _fit_hypotheses(observations, width, height, seed=0, trials=PROPOSAL_RANSAC_TRIALS,
                    limit=PROPOSAL_HYPOTHESIS_LIMIT):
    if len(observations) < 3:
        return []
    points = np.asarray([[observation["x"], observation["y"]]
                         for observation in observations], dtype=np.float64)
    max_candidates = max((len(observation["candidates"]) for observation in observations))
    targets = np.full((len(observations), max_candidates, 2), np.nan, dtype=np.float64)
    scores = np.zeros((len(observations), max_candidates), dtype=np.float64)
    for index, observation in enumerate(observations):
        for candidate_index, candidate in enumerate(observation["candidates"]):
            targets[index, candidate_index] = _mercator(candidate["lon"], candidate["lat"])
            scores[index, candidate_index] = candidate["score"]
    rng = random.Random(seed)
    hypotheses = []
    for _trial in range(trials):
        indices = rng.sample(range(len(observations)), 3)
        source = points[indices]
        if abs(np.linalg.det(np.column_stack((source[1] - source[0],
                                              source[2] - source[0])))) < width * height * 0.0002:
            continue
        chosen = []
        for index in indices:
            candidates = observations[index]["candidates"]
            candidate_weights = [max(0.05, float(candidate["score"])) ** 3
                                 for candidate in candidates]
            candidate = rng.choices(candidates, weights=candidate_weights, k=1)[0]
            candidate_index = candidates.index(candidate)
            chosen.append(targets[index, candidate_index])
        try:
            coeff = _fit(source, np.asarray(chosen), width, height, order=1)
        except np.linalg.LinAlgError:
            continue
        if not _orientation_ok(coeff, width, height):
            continue
        model_diag = float(np.linalg.norm(coeff[1] + coeff[2]))
        threshold = max(1500.0, min(7500.0, model_diag * 0.025))
        assigned = _assign(points, observations, coeff, width, height, threshold, targets, scores)
        if len(assigned) < 3:
            continue
        spread = _inlier_spread(points, [row[0] for row in assigned], width, height)
        residuals = np.asarray([row[2] for row in assigned])
        score = sum(max(0.2, observations[index]["confidence"]) *
                    max(0.2, candidate["score"]) for index, candidate, _residual in assigned)
        rms = float(np.sqrt(np.mean(residuals ** 2)))
        rank = (score, len(assigned), -rms, spread[2])
        center = _predict(coeff, np.asarray([[width / 2.0, height / 2.0]]),
                          width, height, 1)[0]
        scale = (np.linalg.norm(coeff[1]) + np.linalg.norm(coeff[2])) / 2.0
        duplicate = None
        for hypothesis in hypotheses:
            old_center = hypothesis["center"]
            old_scale = hypothesis["scale"]
            if (np.linalg.norm(center - old_center) < 100000.0 and
                    0.5 <= scale / max(old_scale, 1.0) <= 2.0):
                duplicate = hypothesis
                break
        current = {"rank": rank, "coeff": coeff, "center": center, "scale": scale,
                   "assigned": assigned, "threshold": threshold}
        if duplicate is None:
            hypotheses.append(current)
        elif rank > duplicate["rank"]:
            hypotheses[hypotheses.index(duplicate)] = current
        hypotheses.sort(key=lambda item: item["rank"], reverse=True)
        del hypotheses[limit:]
    return hypotheses


def _hypothesis_bbox(coeff, width, height):
    center = _predict(coeff, np.asarray([[width / 2.0, height / 2.0]]), width, height, 1)[0]
    corners = _predict(coeff, np.asarray([[0.0, 0.0], [width, 0.0],
                                         [width, height], [0.0, height]]), width, height, 1)
    extent_x = max(abs(float(point[0] - center[0])) for point in corners)
    extent_y = max(abs(float(point[1] - center[1])) for point in corners)
    lon = math.degrees(float(center[0]) / EARTH_RADIUS_M)
    lat = math.degrees(2.0 * math.atan(math.exp(float(center[1]) / EARTH_RADIUS_M)) - math.pi / 2.0)
    width_m = 2.0 * extent_x * PROPOSAL_FOOTPRINT_EXPANSION
    height_m = 2.0 * extent_y * PROPOSAL_FOOTPRINT_EXPANSION
    return _bounded_bbox(lon, lat, width_m, height_m,
                         max_window_km=PROPOSAL_FIT_WINDOW_MAX_KM)


def _candidate_country_scores(observations, box):
    scores = {}
    west, south, east, north = box
    for observation in observations:
        by_country = {}
        for candidate in observation["candidates"]:
            country = candidate.get("country")
            if (country and west <= candidate["lon"] <= east and
                    south <= candidate["lat"] <= north):
                by_country[country] = max(by_country.get(country, 0.0), candidate["score"])
        for country, score in by_country.items():
            scores[country] = scores.get(country, 0.0) + score
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def _proposal_country_filter(observations, box):
    ranked_countries = _candidate_country_scores(observations, box)
    total = sum(score for _country, score in ranked_countries)
    if not ranked_countries or total <= 0:
        return None
    top_country, top_score = ranked_countries[0]
    return [top_country] if top_score / total >= 0.85 else None


def _generate_region_proposals(result, gazetteer, width=None, height=None, seed=0):
    width, height = map(int, (width, height) if width and height else
                        (result.get("size_wh") or (result.get("image_width", 0),
                                                    result.get("image_height", 0))))
    labels = _proposal_labels(result)
    observations = _proposal_observations(labels, gazetteer)
    votes = _vote_proposals(observations)
    hypotheses = _fit_hypotheses(observations, width, height, seed)
    fitted = []
    for hypothesis in hypotheses:
        fitted.append({"box": _hypothesis_bbox(hypothesis["coeff"], width, height),
                       "source": "fit-hypothesis", "score": float(hypothesis["rank"][0])})
    proposals = []
    for proposal in fitted + votes:
        center_lon = (proposal["box"][0] + proposal["box"][2]) / 2.0
        center_lat = (proposal["box"][1] + proposal["box"][3]) / 2.0
        duplicate = False
        for existing in proposals:
            other_lon = (existing["box"][0] + existing["box"][2]) / 2.0
            other_lat = (existing["box"][1] + existing["box"][3]) / 2.0
            distance = float(np.linalg.norm(_local_xy(center_lon, center_lat, other_lon, other_lat)))
            if distance < 100000.0:
                duplicate = True
                if proposal["source"] == "fit-hypothesis" and existing["source"] != "fit-hypothesis":
                    existing.update(proposal)
                break
        if not duplicate:
            proposals.append(proposal)
        if len(proposals) >= PROPOSAL_LIMIT:
            break
    for proposal in proposals:
        center_lon = (proposal["box"][0] + proposal["box"][2]) / 2.0
        center_lat = (proposal["box"][1] + proposal["box"][3]) / 2.0
        available = set(getattr(gazetteer, "country_ids", {}))
        central_west, central_south, central_east, central_north = PROPOSAL_CENTRAL_REGION_BOUNDS
        iberia_west, iberia_south, iberia_east, iberia_north = PROPOSAL_IBERIA_REGION_BOUNDS
        if (central_west <= center_lon <= central_east and
                central_south <= center_lat <= central_north and
                set(CENTRAL_EUROPE_COUNTRIES) <= available):
            proposal["countries"] = list(CENTRAL_EUROPE_COUNTRIES)
            proposal["country_only"] = True
        elif (iberia_west <= center_lon <= iberia_east and
              iberia_south <= center_lat <= iberia_north and
              {"ES", "PT"} <= available):
            proposal["countries"] = ["ES", "PT"]
        else:
            countries = _proposal_country_filter(observations, proposal["box"])
            if countries:
                proposal["countries"] = countries
    return proposals


def _coarse_search_boxes(result, gazetteer, cell_size=PROPOSAL_GRID_DEGREES, top_k=PROPOSAL_LIMIT):
    proposals = _generate_region_proposals(result, gazetteer)
    return [tuple(proposal["box"]) for proposal in proposals[:top_k]]


def georeference(result: dict, gazetteer=None, seed: int=0, progress=None, region=None) -> dict:
    width, height = map(int, result.get('size_wh') or
                        (result.get("image_width", 0), result.get("image_height", 0)))
    if width <= 0 or height <= 0:
        return {'version': GEOREF_VERSION, 'status': 'not_found', 'reason': 'map dimensions are missing', 'matches': [], 'word_points': []}
    owns_gazetteer = gazetteer is None
    try:
        gaz = gazetteer or Gazetteer(progress=progress)
    except Exception as exc:
        return {"version": GEOREF_VERSION, "status": "unavailable",
                "reason": f"gazetteer unavailable: {str(exc) or type(exc).__name__}",
                "summary": {"words_considered": sum(1 for word in result.get("words", [])
                                                        if word.get("zone", "map") == "map"),
                            "matches": 0, "inliers": 0, "rms_km": None, "confidence": 0.0,
                            "scale_m_per_px": None, "scale_denominator_300dpi": None,
                            "footprint": None, "center": None, "area_label": None},
                "matches": [], "word_matches": {}, "word_points": [], "gazetteer_id": None}
    try:
        return _georeference_with_gazetteer(result, gaz, seed, progress, region, True)
    finally:
        if owns_gazetteer:
            gaz.close()


def _georeference_with_gazetteer(result, gaz, seed, progress, region, use_coarse):
    width, height = map(int, result.get('size_wh') or
                        (result.get("image_width", 0), result.get("image_height", 0)))
    selected_region = region if region is not None else result.get("region")
    if selected_region:
        if isinstance(selected_region, str):
            selected_region = parse_region(selected_region, available_countries())
        if hasattr(gaz, "set_region"):
            gaz.set_region(selected_region)
        observations = _observations(result, NameMatcher(gaz))
        georef = _georeference_region(result, gaz, observations, width, height, seed)
        georef["search"] = {"mode": "region-hint"}
        return georef
    if use_coarse and isinstance(gaz, Gazetteer) and hasattr(gaz, "set_region"):
        step1_started = time.perf_counter()
        proposals = _generate_region_proposals(result, gaz, width, height, seed)
        step1_seconds = time.perf_counter() - step1_started
        if not proposals:
            gaz.set_region(None)
            step2_started = time.perf_counter()
            observations = _observations(result, NameMatcher(gaz))
            georef = _georeference_region(result, gaz, observations, width, height, seed)
            georef["search"] = {"mode": "exhaustive-fallback", "proposals": [],
                                "chosen_proposal": None,
                                "step1_seconds": round(step1_seconds, 4),
                                "step2_seconds": round(time.perf_counter() - step2_started, 4)}
            return georef
        candidates = []
        proposal_rows = []
        for proposal in proposals:
            row = {"box": [round(float(value), 5) for value in proposal["box"]],
                   "source": proposal["source"], "score": round(float(proposal["score"]), 5),
                   "seconds": None, "evaluated": False}
            if proposal.get("countries"):
                row["countries"] = proposal["countries"]
            if proposal.get("country_only"):
                row["restriction"] = "country-set"
            proposal_rows.append(row)
        step2_seconds = 0.0
        chosen_index = None
        seen_regions = {}
        for index, proposal in enumerate(proposals):
            step2_started = time.perf_counter()
            fine_region = {} if proposal.get("country_only") else {"bbox": proposal["box"]}
            if proposal.get("countries"):
                fine_region["countries"] = proposal["countries"]
            region_key = (tuple(sorted(fine_region.get("countries") or ())),
                          tuple(round(float(v), 5) for v in fine_region.get("bbox") or ()))
            if region_key in seen_regions:
                proposal_rows[index]["duplicate_of"] = seen_regions[region_key]
                continue
            seen_regions[region_key] = index
            gaz.set_region(fine_region)
            observations = _observations(result, NameMatcher(gaz))
            georef = _georeference_region(result, gaz, observations, width, height, seed)
            elapsed = time.perf_counter() - step2_started
            step2_seconds += elapsed
            proposal_rows[index]["seconds"] = round(elapsed, 4)
            proposal_rows[index]["evaluated"] = True
            candidates.append((georef, _georef_result_rank(georef), index))
            summary = georef.get("summary") or {}
            strong = (summary.get("inliers", 0) >= PROPOSAL_EARLY_EXIT_INLIERS and
                      summary.get("confidence", 0.0) >= PROPOSAL_EARLY_EXIT_CONFIDENCE)
            regional = (proposal.get("countries") and
                        summary.get("inliers", 0) >= PROPOSAL_COUNTRY_EARLY_EXIT_INLIERS and
                        summary.get("confidence", 0.0) >= PROPOSAL_COUNTRY_EARLY_EXIT_CONFIDENCE)
            if georef.get("status") == "found" and (strong or regional):
                chosen_index = index
                break
        gaz.set_region(None)
        accepted = [item for item in candidates if item[0].get("status") == "found"]
        if accepted:
            if chosen_index is not None:
                best_result = next(item[0] for item in candidates if item[2] == chosen_index)
            else:
                best_result, _rank, chosen_index = max(accepted, key=lambda item: item[1])
        else:
            best_result, _rank, chosen_index = max(candidates, key=lambda item: _georef_failed_rank(item[0]))
        chosen_proposal = proposal_rows[chosen_index] if chosen_index is not None else None
        completion = None
        box = _completion_box(best_result, proposals[chosen_index]) if chosen_index is not None else None
        if box:
            completion_started = time.perf_counter()
            gaz.set_region({"bbox": box})
            observations = _observations(result, NameMatcher(gaz))
            completed = _georeference_region(result, gaz, observations, width, height, seed,
                                             seed_model=best_result["transform"])
            gaz.set_region(None)
            accepted_completion = (completed.get("status") == "found" and
                                   completed["summary"]["inliers"] >= best_result["summary"]["inliers"])
            completion = {"box": [round(float(value), 5) for value in box],
                          "accepted": accepted_completion,
                          "seconds": round(time.perf_counter() - completion_started, 4)}
            if accepted_completion:
                best_result = completed
        best_result["search"] = {"mode": "two-step", "proposals": proposal_rows,
                                  "chosen_proposal": chosen_proposal,
                                  "completion": completion,
                                  "step1_seconds": round(step1_seconds, 4),
                                  "step2_seconds": round(step2_seconds, 4)}
        return best_result
    if hasattr(gaz, "set_region"):
        gaz.set_region(None)
    started = time.perf_counter()
    observations = _observations(result, NameMatcher(gaz))
    georef = _georeference_region(result, gaz, observations, width, height, seed)
    georef["search"] = {"mode": "exhaustive", "step1_seconds": 0.0,
                        "step2_seconds": round(time.perf_counter() - started, 4)}
    return georef


def _georef_result_rank(georef):
    matches = [row for row in georef.get("matches", []) if row.get("inlier")]
    score = 0.0
    for row in matches:
        candidate = next((candidate for candidate in row.get("candidates", [])
                          if str(candidate.get("id")) == str(row.get("geonames_id"))), None)
        if candidate:
            score += max(0.2, float(row.get("confidence", 0.0))) * max(0.2, float(candidate["score"]))
    summary = georef.get("summary") or {}
    rms = summary.get("rms_km")
    coverage = summary.get("coverage") or 0.0
    return score, len(matches), -(float(rms) if rms is not None else math.inf), float(coverage)


def _georef_failed_rank(georef):
    summary = georef.get("summary") or {}
    return (int(summary.get("inliers", 0) or 0), float(summary.get("confidence", 0.0) or 0.0),
            -float(summary.get("rms_km") or math.inf))


def _seeded_fit(transform, observations, width, height):
    model = {'coeff': np.column_stack((transform['easting'], transform['northing'])),
             'order': transform['order'], 'lon0': transform['lon0'], 'lat0': transform['lat0']}
    threshold = _inlier_threshold(model['coeff'], width, height, model['order'])
    assigned, used = _local_assign(model, observations, width, height, threshold)
    if len(assigned) < 3:
        return (None, 'too few matching place names')
    points = np.asarray([[o['x'], o['y']] for o in observations], dtype=np.float64)
    fit = {'points': points, 'assigned': assigned, 'threshold': threshold}
    fit['points'] = _anchored_points(fit, used)
    return (fit, None)


def _completion_box(georef, proposal):
    footprint = (georef.get("summary") or {}).get("footprint")
    if georef.get("status") != "found" or not footprint or proposal.get("country_only"):
        return None
    lons = [point[0] for point in footprint]
    lats = [point[1] for point in footprint]
    margin_lon = (max(lons) - min(lons)) * COMPLETION_MARGIN
    margin_lat = (max(lats) - min(lats)) * COMPLETION_MARGIN
    box = [max(-180.0, min(lons) - margin_lon), max(-85.0, min(lats) - margin_lat),
           min(180.0, max(lons) + margin_lon), min(85.0, max(lats) + margin_lat)]
    west, south, east, north = proposal["box"]
    inside = box[0] >= west and box[1] >= south and box[2] <= east and box[3] <= north
    if inside and not proposal.get("countries"):
        return None
    return box


def _georeference_region(result, gaz, observations, width, height, seed, seed_model=None):
    fit = None
    failure = "too few matching place names"
    if seed_model is not None and len(observations) >= 3:
        fit, failure = _seeded_fit(seed_model, observations, width, height)
    elif len(observations) >= 3:
        fit, failure = _ransac(observations, width, height, seed)
    base = {'version': GEOREF_VERSION, 'status': 'not_found', 'reason': None, 'summary': {'words_considered': sum((1 for w in result.get('words', []) if w.get('zone') == 'map')), 'matches': len(observations), 'inliers': 0, 'rms_km': None, 'confidence': 0.0, 'scale_m_per_px': None, 'scale_denominator_300dpi': None, 'footprint': None, 'center': None, 'area_label': None}, 'matches': [], 'word_points': []}
    metadata = getattr(gaz, "metadata", {}) or {}
    base["gazetteer_id"] = {"version_id": metadata.get("version_id"),
                            "coverage": metadata.get("coverage"),
                            "fetched_at": metadata.get("fetched_at"),
                            "content_hash": metadata.get("content_hash")}
    if len(observations) < 3:
        base['reason'] = 'too few matching place names'
        return base
    if fit is None:
        base['reason'] = failure
        return base
    refined = _iterative_refinement(fit, observations, width, height)
    points, keep, residuals, threshold = _fit_quality(refined, observations, width, height)
    kept_positions = np.flatnonzero(keep)
    keep_indices = [refined['indices'][i] for i in kept_positions]
    dx, dy, hull = _inlier_spread(points, keep_indices, width, height)
    inlier_count = len(kept_positions)
    model = _model_dict(refined, width, height)
    matches = []
    word_matches = {}
    inlier_names = []
    for i, obs in enumerate(observations):
        selected_pos = next((j for j, obs_ix in enumerate(refined['indices']) if obs_ix == i), None)
        if selected_pos is not None:
            candidate = refined['candidates'][selected_pos]
            residual = float(residuals[selected_pos])
            inlier = bool(keep[selected_pos])
        else:
            candidate, residual, inlier = (None, None, False)
        row = {'kind': obs['kind'], 'id': obs['id'], 'group_id': obs.get('group_id'), 'word_ids': obs['word_ids'], 'text': obs['text'], 'x': obs['x'], 'y': obs['y'], 'confidence': obs['confidence'], 'candidates': obs['candidates']}
        if candidate:
            row.update({'name': candidate['name'], 'matched_name': candidate['matched_name'], 'geonames_id': candidate['id'], 'lat': candidate['lat'], 'lon': candidate['lon'], 'inlier': inlier, 'residual_m': residual})
            if inlier:
                inlier_names.append(candidate)
            for word_id in obs['word_ids']:
                word_matches[word_id] = {k: row[k] for k in ('name', 'matched_name', 'geonames_id', 'lat', 'lon', 'inlier', 'residual_m', 'kind', 'id', 'x', 'y')}
        else:
            row.update({'name': None, 'matched_name': None, 'geonames_id': None, 'lat': None, 'lon': None, 'inlier': False, 'residual_m': None})
        matches.append(row)
    rms_m = float(np.sqrt(np.mean(residuals[keep] ** 2))) if inlier_count else None
    mpp_x = float(np.linalg.norm(refined['coeff'][1])) / width
    mpp_y = float(np.linalg.norm(refined['coeff'][2])) / height
    mpp = (mpp_x + mpp_y) / 2
    scale_denom = mpp * 300 / 0.0254
    center_geo = pixel_to_geo({'transform': model}, width / 2, height / 2)
    corners = _polygon_for_result(result, width, height)
    footprint = [pixel_to_geo({'transform': model}, x, y) for x, y in corners]
    valid_footprint = all((p and -180 <= p[0] <= 180 and (-85 <= p[1] <= 85) for p in footprint))
    labels = sorted(inlier_names, key=lambda c: (-c['population'], c['name']))
    area_label = labels[0]['name'] if labels else None
    rms_km = rms_m / 1000 if rms_m is not None else None
    confidence = min(1.0, inlier_count / max(8.0, min(30.0, len(observations) * 0.25)) * min(1.0, hull / 0.24) * math.exp(-((rms_km or 99) / 8.0)))
    reasons = []
    if inlier_count < MIN_INLIERS:
        reasons.append(f'only {inlier_count} matching places')
    if min(dx, dy) < 0.2 or hull < 0.06:
        reasons.append('matches are too close together')
    if rms_m is None or rms_m > 15000 or rms_m > threshold * 1.4:
        reasons.append('matches are too scattered')
    if not valid_footprint:
        reasons.append('the fitted map footprint is not geographically valid')
    if not 0.15 <= mpp <= 500 or not 0.33 <= mpp_x / max(mpp_y, 1e-09) <= 3.0:
        reasons.append('implausible map scale')
    if confidence < 0.12:
        reasons.append('low georeferencing confidence')
    summary = {'words_considered': base['summary']['words_considered'], 'matches': len(observations), 'inliers': inlier_count, 'rms_km': round(rms_km, 3) if rms_km is not None else None, 'confidence': round(confidence, 4), 'scale_m_per_px': round(mpp, 4), 'scale_denominator_300dpi': int(round(scale_denom)), 'footprint': footprint if valid_footprint else None, 'center': center_geo if valid_footprint else None, 'area_label': area_label, 'coverage': round(hull, 4), 'transformation_order': refined['order'], 'threshold_m': round(threshold, 1)}
    if reasons:
        base.update(status='not_found', reason='; '.join(reasons), summary=summary, matches=matches, word_matches=word_matches)
        return base
    word_points = []
    for word in result.get('words', []):
        polygon = word.get('polygon') or []
        if len(polygon) < 3:
            continue
        x, y = _polygon_centroid(polygon)
        lonlat = pixel_to_geo({'transform': model}, float(x), float(y))
        if lonlat is None or not all((math.isfinite(value) for value in lonlat)) or not (-180 <= lonlat[0] <= 180 and -85 <= lonlat[1] <= 85):
            continue
        point = {'id': word.get('id'), 'text': str(word.get('text') or ''), 'x': float(x), 'y': float(y), 'lon': float(lonlat[0]), 'lat': float(lonlat[1]), 'confidence': float(word.get('confidence', 0.0))}
        if word.get('group_id') is not None:
            point['group_id'] = word['group_id']
        word['lon'] = point['lon']
        word['lat'] = point['lat']
        word_points.append(point)
    base.update(status='found', reason=None, summary=summary, matches=matches, word_matches=word_matches, transform=model, word_points=word_points)
    return base

def geojson(georef: dict, map_id: str | None=None) -> dict:
    features = []
    if georef.get('status') == 'found':
        for point in georef.get('word_points', []):
            properties = {'kind': 'word', 'id': point.get('id'), 'text': point.get('text', ''), 'lat': point['lat'], 'lon': point['lon'], 'x': point.get('x'), 'y': point.get('y'), 'confidence': point.get('confidence')}
            if point.get('group_id') is not None:
                properties['group_id'] = point['group_id']
            features.append({'type': 'Feature', 'id': point.get('id'), 'geometry': {'type': 'Point', 'coordinates': [point['lon'], point['lat']]}, 'properties': properties})
    for match in georef.get('matches', []):
        if not match.get('inlier') or match.get('lon') is None:
            continue
        if match.get('kind') == 'word':
            continue
        features.append({'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [match['lon'], match['lat']]}, 'properties': {'kind': match['kind'], 'id': match['id'], 'word_ids': match.get('word_ids', []), 'text': match['text'], 'place': match['name'], 'geonames_id': match['geonames_id'], 'confidence': match['confidence'], 'residual_km': round(match['residual_m'] / 1000, 3)}})
    summary = georef.get('summary') or {}
    if summary.get('footprint'):
        coordinates = [[list(point) for point in summary['footprint']]]
        if coordinates[0] and coordinates[0][0] != coordinates[0][-1]:
            coordinates[0].append(coordinates[0][0])
        features.append({'type': 'Feature', 'geometry': {'type': 'Polygon', 'coordinates': coordinates}, 'properties': {'kind': 'footprint', 'map_id': map_id, 'confidence': summary.get('confidence'), 'rms_km': summary.get('rms_km')}})
    return {'type': 'FeatureCollection', 'features': features}

