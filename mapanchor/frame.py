from __future__ import annotations
import time
import cv2
import numpy as np
FRAME_VERSION = 'frame-v2'
WORK = 2000
MIN_SIDE_COV = 0.62
ZONES = ('map', 'frame', 'margin', 'unknown')

def _paper_mask(gray):
    h, w = gray.shape
    b = max(4, int(0.015 * min(h, w)))
    strip = np.concatenate([gray[:b].ravel(), gray[-b:].ravel(), gray[:, :b].ravel(), gray[:, -b:].ravel()])
    center = gray[h // 4:3 * h // 4, w // 4:3 * w // 4]
    paper_level = float(np.percentile(center, 60))
    dark = strip < paper_level - 70
    if dark.mean() < 0.12:
        return (np.full_like(gray, 255), False)
    bg_level = float(np.median(strip[dark]))
    thr = (bg_level + paper_level) / 2
    blur = cv2.GaussianBlur(gray, (0, 0), 2)
    m = (blur > thr).astype(np.uint8) * 255
    k = max(5, int(0.006 * min(h, w)) | 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    if n <= 1:
        return (np.full_like(gray, 255), False)
    big = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    m = (lab == big).astype(np.uint8) * 255
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(m)
    cv2.drawContours(filled, cnts, -1, 255, -1)
    if filled.mean() / 255 < 0.25:
        return (np.full_like(gray, 255), False)
    return (filled, True)

def _skew(dark, size):
    lines = cv2.HoughLinesP(dark, 1, np.pi / 720, threshold=80, minLineLength=int(0.12 * size), maxLineGap=6)
    if lines is None:
        return 0.0
    angs, wts = ([], [])
    for x0, y0, x1, y1 in lines.reshape(-1, 4):
        a = np.degrees(np.arctan2(y1 - y0, x1 - x0))
        a = (a + 90) % 180 - 90
        if abs(a) <= 12:
            angs.append(a)
        elif abs(abs(a) - 90) <= 12:
            angs.append(a - 90 if a > 0 else a + 90)
        else:
            continue
        wts.append(np.hypot(x1 - x0, y1 - y0))
    if not angs or sum(wts) < 0.5 * size:
        return 0.0
    order = np.argsort(angs)
    a, wt = (np.array(angs)[order], np.array(wts)[order])
    c = np.cumsum(wt)
    return float(a[np.searchsorted(c, c[-1] / 2)])

def _rotation(shape, angle):
    h, w = shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = (abs(M[0, 0]), abs(M[0, 1]))
    nw, nh = (int(round(h * sin + w * cos)), int(round(h * cos + w * sin)))
    M[0, 2] += nw / 2 - w / 2
    M[1, 2] += nh / 2 - h / 2
    return (M, (nw, nh))

def _candidates(lmap, axis, extent_lo, extent_hi, min_cov=0.15, keep=32, drift=6):
    span = max(1, extent_hi - extent_lo)
    prof = (lmap > 0).sum(axis=1 - axis).astype(np.float32) / span
    if prof.size < 3:
        return []
    sm = np.maximum.reduce([np.roll(prof, k) for k in range(-3, 4)])
    peaks = np.where((prof >= sm - 1e-06) & (prof >= min_cov))[0]
    peaks = sorted(peaks, key=lambda p: -prof[p])
    taken = []
    for p in peaks:
        if all((abs(p - q) > 3 for q in taken)):
            taken.append(int(p))
        if len(taken) >= keep:
            break
    out = []
    lm = lmap > 0 if axis == 0 else (lmap > 0).T
    n_across = lm.shape[0]
    for p in sorted(taken):
        ind = _tracked_indicator(lm, p, n_across, drift)
        out.append((p, ind, float(prof[p])))
    return out

def _tracked_indicator(lm, p, n_across, w, n_seg=24, step=2):
    along = lm.shape[1]
    offs = np.arange(-w, w + 1)
    rows = np.clip(p + offs[:, None] + np.arange(-2, 3)[None, :], 0, n_across - 1)
    win = lm[rows.ravel()].reshape(len(offs), 5, along).any(axis=1)
    edges = np.linspace(0, along, n_seg + 1).astype(int)
    cnt = np.stack([win[:, a:b].sum(axis=1) for a, b in zip(edges[:-1], edges[1:])], 1).astype(np.float64)
    cnt -= 0.02 * np.abs(offs)[:, None] * (edges[1:] - edges[:-1])[None, :] / max(1, w)
    score = cnt[:, 0].copy()
    back = np.zeros((len(offs), n_seg), int)
    for k in range(1, n_seg):
        best = np.full(len(offs), -1e+18)
        arg = np.zeros(len(offs), int)
        for d in range(-step, step + 1):
            prev = np.roll(score, d)
            if d > 0:
                prev[:d] = -1e+18
            elif d < 0:
                prev[d:] = -1e+18
            better = prev > best
            best[better] = prev[better]
            arg[better] = (np.arange(len(offs)) - d)[better]
        score = best + cnt[:, k]
        back[:, k] = arg
    path = [int(np.argmax(score))]
    for k in range(n_seg - 1, 0, -1):
        path.append(back[path[-1], k])
    path = path[::-1]
    ind = np.empty(along, np.float32)
    for k, (a, b) in enumerate(zip(edges[:-1], edges[1:])):
        ind[a:b] = win[path[k], a:b]
    return ind

def _cov_table(cands, other_pos):
    n, m = (len(cands), len(other_pos))
    tab = np.zeros((n, m, m), np.float32)
    pos = np.array(other_pos)
    for i, (_p, ind, _c) in enumerate(cands):
        P = np.concatenate([[0], np.cumsum(ind)])
        lo = np.clip(pos, 0, len(ind))
        num = P[lo][None, :] - P[lo][:, None]
        den = (lo[None, :] - lo[:, None]).astype(np.float32)
        with np.errstate(divide='ignore', invalid='ignore'):
            tab[i] = np.where(den > 0, num / np.maximum(den, 1), 0)
    return tab

def _seg_cov(ind, a, b):
    a, b = (int(max(0, min(a, b))), int(min(len(ind), max(a, b))))
    return float(ind[a:b].mean()) if b > a else 0.0

def _trace_side(lmap, horizontal, pos, a, b, guard, n=16):
    pts = []
    edges = np.linspace(a, b, n + 1)
    for s0, s1 in zip(edges[:-1], edges[1:]):
        s0, s1 = (int(s0), int(max(s1, s0 + 1)))
        lo, hi = (int(max(0, pos - guard)), int(pos + guard + 1))
        if horizontal:
            win = lmap[lo:hi, s0:s1]
            prof = (win > 0).sum(axis=1)
        else:
            win = lmap[s0:s1, lo:hi]
            prof = (win > 0).sum(axis=0)
        if prof.size == 0 or prof.max() < 0.3 * (s1 - s0):
            continue
        idx = np.where(prof >= prof.max() * 0.8)[0]
        best = idx[np.argmin(np.abs(idx + lo - pos))]
        pts.append(((s0 + s1) / 2, float(lo + best)))
    return pts

def _fit_line(pts):
    p = np.array(pts, np.float64)
    keep = np.ones(len(p), bool)
    for _ in range(3):
        if keep.sum() < 2:
            break
        A = np.c_[p[keep, 0], np.ones(keep.sum())]
        coef, *_ = np.linalg.lstsq(A, p[keep, 1], rcond=None)
        res = np.abs(p[:, 1] - (coef[0] * p[:, 0] + coef[1]))
        keep = res <= max(2.0, np.median(res[keep]) * 3)
    return (coef, p, res)

def detect_frame(img_bgr, word_polygons=None, debug: dict | None=None) -> dict:
    t0 = time.perf_counter()
    H0, W0 = img_bgr.shape[:2]
    s = min(1.0, WORK / max(H0, W0))
    gray0 = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    if s < 1:
        f = int(np.ceil(1 / s))
        gray0 = cv2.erode(gray0, np.ones((f, f), np.uint8))
        gray = cv2.resize(gray0, (max(1, int(W0 * s)), max(1, int(H0 * s))), interpolation=cv2.INTER_AREA)
    else:
        gray = gray0
    del gray0
    h, w = gray.shape
    size = min(h, w)
    paper, has_bg = _paper_mask(gray)
    k = max(15, int(0.008 * max(h, w)) | 1)
    bh = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    ink = float(np.percentile(gray[paper > 0], 2))
    ground = float(np.percentile(gray[paper > 0], 60))
    thr = max(20.0, 0.3 * (ground - ink))
    dark = (bh > thr).astype(np.uint8) * 255
    er = max(3, int(0.004 * size))
    paper_in = cv2.erode(paper, cv2.getStructuringElement(cv2.MORPH_RECT, (2 * er + 1, 2 * er + 1)))
    edge = max(3, int(0.006 * size))
    paper_in[:edge] = 0
    paper_in[-edge:] = 0
    paper_in[:, :edge] = 0
    paper_in[:, -edge:] = 0
    dark &= paper_in
    if word_polygons:
        tmask = np.zeros_like(dark)
        for poly in word_polygons:
            pts = np.round(np.asarray(poly, np.float64) * s).astype(np.int32)
            if len(pts) >= 3:
                cv2.fillPoly(tmask, [pts], 255)
        tmask = cv2.dilate(tmask, np.ones((3, 3), np.uint8))
        dark &= ~tmask
    angle = _skew(dark, size)
    M, (rw, rh) = _rotation((h, w), angle)
    Minv = cv2.invertAffineTransform(M)
    darkr = cv2.warpAffine(dark, M, (rw, rh), flags=cv2.INTER_NEAREST) if abs(angle) > 0.02 else dark
    paperr = cv2.warpAffine(paper, M, (rw, rh), flags=cv2.INTER_NEAREST) if abs(angle) > 0.02 else paper
    ys, xs = np.where(paperr > 0)
    py0, py1, px0, px1 = (int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max()))
    pw, ph = (px1 - px0, py1 - py0)
    L = max(21, int(0.03 * min(pw, ph)))
    Hm = cv2.morphologyEx(cv2.dilate(darkr, np.ones((3, 1), np.uint8)), cv2.MORPH_OPEN, np.ones((1, L), np.uint8))
    Vm = cv2.morphologyEx(cv2.dilate(darkr, np.ones((1, 3), np.uint8)), cv2.MORPH_OPEN, np.ones((L, 1), np.uint8))
    drift = max(3, int(0.004 * min(pw, ph)))
    rows = _candidates(Hm, 0, px0, px1, drift=drift)
    cols = _candidates(Vm, 1, py0, py1, drift=drift)
    ones_h, ones_v = (np.ones(rw, np.float32), np.ones(rh, np.float32))
    rows_v = [(py0, ones_h, 1.0), (py1, ones_h, 1.0)]
    cols_v = [(px0, ones_v, 1.0), (px1, ones_v, 1.0)]
    R = rows + rows_v
    C = cols + cols_v
    rvirt = np.array([False] * len(rows) + [True, True])
    cvirt = np.array([False] * len(cols) + [True, True])
    rpos = [c[0] for c in R]
    cpos = [c[0] for c in C]
    covR = _cov_table(R, cpos)
    covC = _cov_table(C, rpos)
    nR, nC = (len(R), len(C))
    ti, bi, li, ri = np.meshgrid(np.arange(nR), np.arange(nR), np.arange(nC), np.arange(nC), indexing='ij')
    rp, cp = (np.array(rpos), np.array(cpos))
    ok = (rp[bi] - rp[ti] >= 0.25 * ph) & (cp[ri] - cp[li] >= 0.25 * pw)
    covs = np.stack([covR[ti, li, ri], covR[bi, li, ri], covC[li, ti, bi], covC[ri, ti, bi]], -1)
    nvirt = rvirt[ti].astype(int) + rvirt[bi] + cvirt[li] + cvirt[ri]
    ok &= nvirt <= 1
    mincov = covs.min(-1)
    ok &= mincov >= MIN_SIDE_COV
    idx = np.argwhere(ok)
    e_out = 0.03 * size

    def corner_stats(rc):
        t_, b_, l_, r_ = rc
        n_real = n_clean = n_cross = 0
        for ri_, ci_, sx, sy in ((t_, l_, -1, -1), (t_, r_, 1, -1), (b_, l_, -1, 1), (b_, r_, 1, 1)):
            if rvirt[ri_] or cvirt[ci_]:
                continue
            n_real += 1
            y, x = (rpos[ri_], cpos[ci_])
            ch = _seg_cov(R[ri_][1], x + sx * e_out, x + sx * e_out / 3)
            cv_ = _seg_cov(C[ci_][1], y + sy * e_out, y + sy * e_out / 3)
            inked = _seg_cov(R[ri_][1], x, x - sx * e_out) >= 0.2 and _seg_cov(C[ci_][1], y, y - sy * e_out) >= 0.2
            n_clean += ch < 0.35 and cv_ < 0.35 and inked
            n_cross += ch > 0.6 and cv_ > 0.6
        return (n_real, n_clean, n_cross)
    rects = []
    for t_, b_, l_, r_ in idx:
        area = (rpos[b_] - rpos[t_]) * (cpos[r_] - cpos[l_])
        rects.append({'ix': (int(t_), int(b_), int(l_), int(r_)), 'area': float(area), 'mincov': float(mincov[t_, b_, l_, r_]), 'covs': [round(float(c), 3) for c in covs[t_, b_, l_, r_]], 'nvirt': int(nvirt[t_, b_, l_, r_])})
    rects.sort(key=lambda r: -r['area'])

    def reaches_edge(rc):
        t_, b_, l_, r_ = rc['ix']
        y0_, y1_, x0_, x1_ = (rpos[t_], rpos[b_], cpos[l_], cpos[r_])
        fy, fx = (0.12 * (y1_ - y0_), 0.12 * (x1_ - x0_))
        checks = []
        if rvirt[t_]:
            checks += [(C[l_][1], y0_, y0_ + fy), (C[r_][1], y0_, y0_ + fy)]
        if rvirt[b_]:
            checks += [(C[l_][1], y1_ - fy, y1_), (C[r_][1], y1_ - fy, y1_)]
        if cvirt[l_]:
            checks += [(R[t_][1], x0_, x0_ + fx), (R[b_][1], x0_, x0_ + fx)]
        if cvirt[r_]:
            checks += [(R[t_][1], x1_ - fx, x1_), (R[b_][1], x1_ - fx, x1_)]
        return all((_seg_cov(ind, a, b) >= 0.6 for ind, a, b in checks))

    def outer_ok(rc):
        if 'corners' not in rc:
            rc['corners'] = corner_stats(rc['ix'])
        n_real, n_clean, _ = rc['corners']
        if rc['nvirt'] and (not reaches_edge(rc)):
            return False
        return n_clean >= (3 if n_real == 4 else n_real)
    full = next((rc for rc in rects[:3000] if rc['nvirt'] == 0 and outer_ok(rc)), None)
    part = next((rc for rc in rects[:3000] if rc['nvirt'] == 1 and outer_ok(rc)), None)
    main = full
    if part is not None and (full is None or part['area'] > 1.25 * full['area']):
        main = part
    diag = {'skew_deg': round(angle, 3), 'has_scan_background': bool(has_bg), 'n_row_cands': len(rows), 'n_col_cands': len(cols), 'n_valid_rects': len(rects), 'work_scale': round(s, 5), 'dark_threshold': round(thr, 1)}

    def to_img(pts):
        p = np.asarray(pts, np.float64)
        p = cv2.transform(p[None], Minv)[0] if abs(angle) > 0.02 else p
        return [[round(float(x) / s, 1), round(float(y) / s, 1)] for x, y in p]

    def guard_for(rc_ix):
        t_, b_, l_, r_ = rc_ix
        g = {}
        for key, i, plist in (('t', t_, rpos), ('b', b_, rpos), ('l', l_, cpos), ('r', r_, cpos)):
            others = [abs(q - plist[i]) for j, q in enumerate(plist) if j != i]
            nearest = min(others) if others else 50
            g[key] = int(max(2, min(0.012 * size, nearest / 2 - 1)))
        return g

    def virt_of(rc_ix):
        t_, b_, l_, r_ = rc_ix
        return {'t': bool(rvirt[t_]), 'b': bool(rvirt[b_]), 'l': bool(cvirt[l_]), 'r': bool(cvirt[r_])}
    content = (darkr > 0) & ~((cv2.dilate(Hm, np.ones((3, 3), np.uint8)) > 0) | (cv2.dilate(Vm, np.ones((3, 3), np.uint8)) > 0))
    integral = cv2.integral(content.astype(np.uint8))

    def box_area(ix):
        return float((rpos[ix[1]] - rpos[ix[0]]) * (cpos[ix[3]] - cpos[ix[2]]))

    def ink_sum(ix):
        y0_, y1_, x0_, x1_ = (rpos[ix[0]], rpos[ix[1]], cpos[ix[2]], cpos[ix[3]])
        y0_, y1_ = (max(0, min(rh, y0_)), max(0, min(rh, y1_)))
        x0_, x1_ = (max(0, min(rw, x0_)), max(0, min(rw, x1_)))
        return float(integral[y1_, x1_] - integral[y0_, x1_] - integral[y1_, x0_] + integral[y0_, x0_])

    def nested_chain(outer):
        cur = outer
        chain = []
        diag.setdefault('chains', []).append(chain)
        dmax = 0.06 * size
        total = 0.0
        while True:
            t_, b_, l_, r_ = cur['ix']
            best = None
            for rc in rects:
                T, B, Lx, Rx = rc['ix']
                if rc is cur or rc['nvirt'] != cur['nvirt']:
                    continue
                offs = []
                for key, a_, c_, plist, sign, virt in (('t', t_, T, rpos, 1, rvirt), ('b', b_, B, rpos, -1, rvirt), ('l', l_, Lx, cpos, 1, cvirt), ('r', r_, Rx, cpos, -1, cvirt)):
                    if virt[a_] or virt[c_]:
                        if a_ != c_:
                            offs = None
                            break
                        continue
                    offs.append(sign * (plist[c_] - plist[a_]))
                if not offs or len(offs) < 3:
                    continue
                if min(offs) < 2 or max(offs) > dmax or max(offs) > 2.2 * min(offs) + 4:
                    continue
                if best is not None and min(offs) >= best[0]:
                    continue
                band_d = (ink_sum(cur['ix']) - ink_sum(rc['ix'])) / max(1.0, box_area(cur['ix']) - box_area(rc['ix']))
                in_d = ink_sum(rc['ix']) / max(1.0, box_area(rc['ix']))
                if band_d > 0.6 * in_d + 0.002:
                    continue
                best = (min(offs), rc, max(offs))
            if best is None or total + best[2] > 0.09 * size:
                return cur
            total += best[2]
            cur = best[1]
            chain.append([rpos[cur['ix'][0]], rpos[cur['ix'][1]], cpos[cur['ix'][2]], cpos[cur['ix'][3]], round(cur['mincov'], 3)])
    out = {'version': FRAME_VERSION, 'status': 'none', 'confidence': 0.0, 'method': 'lines', 'polygon': None, 'outer_polygon': None, 'panels': [], 'skew_deg': round(angle, 3), 'warped': False, 'paper_polygon': None, 'diagnostics': diag}
    if has_bg:
        cnts, _ = cv2.findContours(paper, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        c = max(cnts, key=cv2.contourArea)
        c = cv2.approxPolyDP(c, 0.004 * size, True).reshape(-1, 2)
        out['paper_polygon'] = [[round(float(x) / s, 1), round(float(y) / s, 1)] for x, y in c]

    def describe(outer_rc):
        inner_rc = nested_chain(outer_rc)
        ring_in, warp_in = _rect_polygon_hv(Hm, Vm, [rpos, cpos], inner_rc['ix'], virt_of(inner_rc['ix']), guard_for(inner_rc['ix']), size)
        res = {'polygon': to_img(ring_in), 'outer_polygon': None, 'warped': warp_in, 'side_coverage': inner_rc['covs'], 'partial_sides': [k_ for k_, v in virt_of(inner_rc['ix']).items() if v]}
        if inner_rc is not outer_rc:
            ring_out, warp_out = _rect_polygon_hv(Hm, Vm, [rpos, cpos], outer_rc['ix'], virt_of(outer_rc['ix']), guard_for(outer_rc['ix']), size)
            res['outer_polygon'] = to_img(ring_out)
            res['warped'] = warp_in or warp_out
            res['outer_side_coverage'] = outer_rc['covs']
        mc = min(inner_rc['mincov'], outer_rc['mincov']) if inner_rc is not outer_rc else inner_rc['mincov']
        conf = 0.45 + 0.55 * float(np.clip((mc - MIN_SIDE_COV) / (0.97 - MIN_SIDE_COV), 0, 1))
        if inner_rc is not outer_rc:
            conf = min(1.0, conf + 0.1)
        if outer_rc['nvirt']:
            conf *= 0.6
        n_real, n_clean, _ = outer_rc.get('corners', (4, 4, 0))
        if n_clean < n_real:
            conf *= 0.85
        res['confidence'] = round(conf, 3)
        res['status'] = 'partial' if outer_rc['nvirt'] else 'found'
        return (res, inner_rc)
    if main is not None:
        res, inner_rc = describe(main)
        out.update(status=res.pop('status'), confidence=res.pop('confidence'), polygon=res.pop('polygon'), outer_polygon=res.pop('outer_polygon'), warped=res.pop('warped'))
        diag.update(res)
        t_, b_, l_, r_ = main['ix']
        mbox = (cpos[l_], rpos[t_], cpos[r_], rpos[b_])
        taken = [mbox]
        for rc in rects:
            if rc['nvirt'] or rc['area'] < 0.3 * main['area']:
                continue
            T, B, Lx, Rx = rc['ix']
            box = (cpos[Lx], rpos[T], cpos[Rx], rpos[B])
            if any((_overlap(box, o) > 0.05 for o in taken)):
                continue
            if not outer_ok(rc):
                continue
            pres, _ = describe(rc)
            out['panels'].append({k_: pres[k_] for k_ in ('polygon', 'outer_polygon', 'confidence', 'status', 'warped')})
            taken.append(box)
            if len(out['panels']) >= 5:
                break
        if word_polygons:
            out['diagnostics']['words_inside_frac'] = _inside_frac(out['polygon'], word_polygons)
    diag['time_s'] = round(time.perf_counter() - t0, 2)
    if debug is not None:
        debug.update(dark=darkr, Hm=Hm, Vm=Vm, M=M, s=s, rows=rpos, cols=cpos)
    return out

def _rect_polygon_hv(Hm, Vm, posl, rect_ix, virtual, guards, size):
    rpos, cpos = posl
    t_, b_, l_, r_ = rect_ix
    rect = (rpos[t_], rpos[b_], cpos[l_], cpos[r_])
    ring_h, warp_h = _rect_polygon_sides(Hm, Vm, rect, virtual, guards, size)
    return (ring_h, warp_h)

def _rect_polygon_sides(Hm, Vm, rect, virtual, guards, size):
    t, b, l, r = rect
    sides = {}
    warped = False
    for key, horiz, pos, a, c in (('t', True, t, l, r), ('b', True, b, l, r), ('l', False, l, t, b), ('r', False, r, t, b)):
        if virtual[key]:
            sides[key] = (np.array([0.0, pos]), None)
            continue
        pts = _trace_side(Hm if horiz else Vm, horiz, pos, a, c, guards[key])
        if len(pts) < 4:
            sides[key] = (np.array([0.0, float(pos)]), None)
            continue
        coef, p, res = _fit_line(pts)
        tol = max(2.5, 0.0025 * size)
        bad = res > tol
        run = max((len(x) for x in ''.join(('1' if v else '0' for v in bad)).split('0')), default=0)
        if run >= 3:
            warped = True
            sm = p.copy()
            sm[:, 1] = np.array([np.median(p[max(0, i - 1):i + 2, 1]) for i in range(len(p))])
            sides[key] = (coef, sm)
        else:
            sides[key] = (coef, None)

    def inter(hk, vk):
        ha, hb = sides[hk][0]
        va, vb = sides[vk][0]
        den = 1 - ha * va
        y = (ha * vb + hb) / den if abs(den) > 1e-09 else hb
        return (va * y + vb, y)
    tl, tr, br, bl = (inter('t', 'l'), inter('t', 'r'), inter('b', 'r'), inter('b', 'l'))
    ring = [tl]
    if sides['t'][1] is not None:
        ring += [(x, y) for x, y in sides['t'][1][1:-1]]
    ring.append(tr)
    if sides['r'][1] is not None:
        ring += [(x, y) for y, x in sides['r'][1][1:-1]]
    ring.append(br)
    if sides['b'][1] is not None:
        ring += [(x, y) for x, y in sides['b'][1][::-1][1:-1]]
    ring.append(bl)
    if sides['l'][1] is not None:
        ring += [(x, y) for y, x in sides['l'][1][::-1][1:-1]]
    return (ring, warped)

def _overlap(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1.0, small)

def _inside_frac(poly, word_polygons):
    from shapely.geometry import Polygon
    P = Polygon(poly).buffer(0)
    n = sum((1 for wp in word_polygons if len(wp) >= 3 and P.contains(Polygon(wp).buffer(0).representative_point())))
    return round(n / max(1, len(word_polygons)), 3)

def zone_params(size_wh):
    m = min(size_wh)
    return {'tol_out': max(30.0, 0.012 * m), 'tol_in': max(8.0, 0.002 * m)}

def _zone_shapes(frame: dict | None, size_wh):
    if not frame or frame.get('status') == 'none' or (not frame.get('polygon')):
        return None
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    p = zone_params(size_wh)
    fields, bands = ([], [])
    for fr in [frame] + list(frame.get('panels') or []):
        if not fr.get('polygon'):
            continue
        inner = Polygon(fr['polygon']).buffer(0)
        outer = Polygon(fr['outer_polygon']).buffer(0) if fr.get('outer_polygon') else inner
        outer = unary_union([outer, inner])
        fields.append(inner)
        bands.append(outer.buffer(p['tol_out'], join_style=2).difference(inner))
    field = unary_union(fields)
    band = unary_union(bands).difference(field)
    return (field, band)

def zone_words(frame: dict | None, words: list[dict], size_wh) -> list[str]:
    shapes = _zone_shapes(frame, size_wh)
    if shapes is None:
        return ['unknown'] * len(words)
    from shapely.geometry import Polygon
    from shapely.prepared import prep
    field, band = shapes
    pf, pb = (prep(field), prep(band))
    out = []
    for wd in words:
        poly = wd.get('polygon') or []
        if len(poly) < 3:
            out.append('margin')
            continue
        wp = Polygon(poly).buffer(0)
        a = wp.area
        if a <= 0:
            c = wp.centroid
            out.append('map' if field.contains(c) else 'frame' if band.contains(c) else 'margin')
            continue
        if pf.contains(wp):
            out.append('map')
            continue
        fm = wp.intersection(field).area / a if pf.intersects(wp) else 0.0
        fb = wp.intersection(band).area / a if pb.intersects(wp) else 0.0
        if fm >= 0.5:
            out.append('map')
        elif fb >= 0.5:
            out.append('frame')
        elif fm + fb >= 0.5:
            out.append('map' if fm >= fb else 'frame')
        else:
            out.append('margin')
    return out

def group_zone(member_zones: list[str]) -> str:
    if not member_zones:
        return 'unknown'
    counts = {z: member_zones.count(z) for z in ZONES}
    return max(ZONES, key=lambda z: (counts[z], -ZONES.index(z)))

def apply_zones(result: dict, frame: dict | None) -> dict:
    zones = zone_words(frame, result['words'], result['size_wh'])
    for wd, z in zip(result['words'], zones):
        wd['zone'] = z
    zmap = {wd['id']: wd['zone'] for wd in result['words']}
    for g in result['groups']:
        g['zone'] = group_zone([zmap[w] for w in g['words']])
    result['zone_counts'] = {'words': {z: zones.count(z) for z in ZONES}, 'groups': {z: sum((1 for g in result['groups'] if g['zone'] == z)) for z in ZONES}}
    return result
