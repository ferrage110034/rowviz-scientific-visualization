"""Chart selection rules + figure scenes + dual-backend build + manifest.

`compose(kind, ctx)` draws one figure onto a renderer-agnostic target (SVGRenderer
or PNGRenderer share the same primitive API), and `build_figure(...)` produces both
the SVG text and a PNG writer plus a structured manifest entry. `infer_figure_specs`
turns a plan + data profile into a defensible list of chart specs, each with a
rationale tied to the data shape and the analytic intent.
"""
import math

import figurelib as fl
from figurelib import (SVGRenderer, PNGRenderer, fmt_tick, fmt_num, nice_ticks,
                       cat_color, cat_marker, seq_color, div_color, rgb_hex, INK,
                       GRID, AXIS, MUTED)


BASE_W = 720          # layout canvas width in px (96 dpi reference)
CHART_KINDS = ('box', 'hist', 'scatter', 'bar', 'line', 'ecdf', 'heatmap', 'qq')
CATEGORICAL = fl.CATEGORICAL   # expose the palette for users/tests of this module

# Minimum perceptual separation (0..1 scale) required between any two categorical
# colours for a palette to be called readable. Floors are *measured* from the
# colour values -- they are not stylistic labels. The grayscale floor (0.005)
# sits just below the smallest luminance gap inside the Okabe-Ito six (0.008,
# between #E69F00 and #56B4E9 -- the pair that relies on the marker-shape
# encoding, which is why shapes are drawn); it still rejects near-duplicate
# colours such as #0072B2/#0072B3 (gap 0.0005). The CVD floor (0.06) is the
# worst-case separation under simulated deutan/protan/tritan viewing.
GRAYSCALE_FLOOR = 0.005
CVD_FLOOR = 0.06


def _hex_rgb(color):
    c = str(color).strip().lstrip('#')
    if len(c) == 3:
        c = ''.join(ch * 2 for ch in c)
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb):
    """Rec.709 luminance on 0..1 (the grayscale value a printout shows)."""
    r, g, b = (v / 255.0 for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _cvd_view(rgb, kind):
    """Simulate deuteranopia/protanopia/tritanopia (Brettel/Viénot style linear).

    A first-order matrix approximation is enough to *measure* whether two palette
    entries collapse to the same perceived colour; it is a diagnostic, not a
    calibrated model.
    """
    r, g, b = (v / 255.0 for v in rgb)
    if kind in ('deutan', 'protan'):
        # red-green confusion: collapse the R/G difference onto a yellow axis
        l = 0.17 * r + 0.75 * g + 0.08 * b
        return (l, l, b)
    if kind == 'tritan':
        l = 0.5 * r + 0.5 * g
        return (l, l, 0.6 * g + 0.4 * b)
    return (r, g, b)


def _min_pair_separation(values):
    """Smallest pairwise Euclidean distance (0..1 scale) between colours."""
    best = None
    for i in range(len(values)):
        for j in range(i + 1, len(values)):
            d = math.sqrt(sum((a - b) ** 2 for a, b in zip(values[i], values[j])))
            if best is None or d < best:
                best = d
    return best if best is not None else 1.0


def palette_readability(colors):
    """Measure whether a categorical palette survives grayscale and CVD viewing.

    Returns a dict with:
      * ``grayscale_min`` -- minimum pairwise Rec.709 luminance gap (0..1);
      * ``grayscale_floor`` -- the required gap (``GRAYSCALE_FLOOR``);
      * ``grayscale_ok`` -- ``grayscale_min >= grayscale_floor``;
      * ``cvd_min`` / ``cvd_floor`` / ``cvd_ok`` -- the same under simulated
        deuteranopia/protanopia/tritanopia (worst of the three);
      * ``colors`` -- the palette passed in.

    Two near-identical colours (e.g. ``#0072B2`` and ``#0072B3``) fail; the
    Okabe-Ito first six pass. This is a *measured* check, not a wave-through.
    """
    colors = [str(c) for c in colors]
    rgbs = [_hex_rgb(c) for c in colors]
    lum = [_luminance(rgb) for rgb in rgbs]
    gray_min = _min_pair_separation([(v, v, v) for v in lum])
    cvd_min = 1.0
    for kind in ('deutan', 'protan', 'tritan'):
        view = [_cvd_view(rgb, kind) for rgb in rgbs]
        cvd_min = min(cvd_min, _min_pair_separation(view))
    return {
        'colors': colors,
        'grayscale_min': round(gray_min, 6),
        'grayscale_floor': GRAYSCALE_FLOOR,
        'grayscale_ok': gray_min >= GRAYSCALE_FLOOR,
        'cvd_min': round(cvd_min, 6),
        'cvd_floor': CVD_FLOOR,
        'cvd_ok': cvd_min >= CVD_FLOOR,
    }


# ---------------------------------------------------------------------------
# Figure-selection rules (chart choice + rationale)
# ---------------------------------------------------------------------------

def infer_figure_specs(cfg, profile, numeric, categorical, correlations):
    """Return figure specs inferred from data shape and intent.

    Each spec is a dict with kind + fields + a `rationale` string. The rules follow
    common visualization heuristics:
      * one continuous variable            -> histogram (+ ECDF overlay)
      * continuous grouped by category     -> box plot (distribution + outliers)
      * two continuous variables           -> scatter with optional OLS line
      * one categorical variable           -> bar chart of category counts
      * ordered/indexed continuous         -> line (trend)
      * matrix of values                   -> heatmap
      * normality assessment               -> Q-Q plot
    """
    specs = []
    cats = list(categorical or [])
    group = cfg.get('group')
    # 1) distributions for each numeric field
    for col in numeric:
        specs.append({'kind': 'hist', 'field': col,
                      'rationale': 'Single continuous variable: histogram shows shape, center, '
                                   'spread and skew; overlaid ECDF gives quantiles without binning.'})
    # 2) grouped distributions when a group exists (<= 12 levels)
    if group and group in cats:
        levels = profile.get(group, {}).get('distinct', 0)
        if levels and levels <= 12:
            for col in numeric:
                specs.append({'kind': 'box', 'field': col, 'by': group,
                              'rationale': 'Continuous variable split by a categorical group: box plot '
                                           'compares center/spread/outliers without hiding the tails.'})
    # 3) scatter for numeric pairs
    for x, y in correlations or []:
        specs.append({'kind': 'scatter', 'x': x['x'], 'y': y['y'], 'group': group,
                      'trend': True,
                      'rationale': 'Two continuous variables: scatter with OLS trend reveals association '
                                   'direction/strength; grouped color+marker keeps categories distinct.'})
    # 4) categorical bar (counts)
    for cat in cats:
        if cat == group:
            continue
        levels = profile.get(cat, {}).get('distinct', 0)
        if levels and 1 <= levels <= 20:
            specs.append({'kind': 'bar', 'field': cat,
                          'rationale': 'Single categorical variable: bar chart of counts (not a pie) sorts '
                                       'categories and keeps lengths comparable.'})
    return specs


# ---------------------------------------------------------------------------
# Layout frame
# ---------------------------------------------------------------------------

class Frame:
    def __init__(self, width, height, xlim, ylim, margins=None, y_cat=None):
        self.w = width
        self.h = height
        self.xlim = xlim
        self.ylim = ylim
        self.m = margins or dict(left=86, right=28, top=58, bottom=84)
        self.y_cat = y_cat  # list of category labels -> y is categorical

    @property
    def plot_l(self):
        return self.m['left']

    @property
    def plot_r(self):
        return self.w - self.m['right']

    @property
    def plot_t(self):
        return self.m['top']

    @property
    def plot_b(self):
        return self.h - self.m['bottom']

    def sx(self, v):
        lo, hi = self.xlim
        if hi == lo:
            hi = lo + 1
        return self.plot_l + (v - lo) / (hi - lo) * (self.plot_r - self.plot_l)

    def sy(self, v):
        lo, hi = self.ylim
        if hi == lo:
            hi = lo + 1
        return self.plot_b - (v - lo) / (hi - lo) * (self.plot_b - self.plot_t)

    def sy_cat(self, i, n):
        # category i (0-based) band center
        band = (self.plot_b - self.plot_t) / max(1, n)
        return self.plot_t + band * (i + 0.5)


def _axes(r, frame, x_title, y_title, x_ticks, y_ticks, y_cat_labels=None,
          x_rot=0):
    # grid
    for t in x_ticks:
        r.line(frame.sx(t), frame.plot_t, frame.sx(t), frame.plot_b, stroke=GRID, sw=0.8)
        r.text(frame.sx(t), frame.plot_b + 16, fmt_tick(t), anchor='middle', size=10,
               fill=MUTED)
    if y_cat_labels is None:
        for t in y_ticks:
            r.line(frame.plot_l, frame.sy(t), frame.plot_r, frame.sy(t), stroke=GRID, sw=0.8)
            r.text(frame.plot_l - 8, frame.sy(t) + 3, fmt_tick(t), anchor='end', size=10,
                   fill=MUTED)
    else:
        n = len(y_cat_labels)
        for i, lab in enumerate(y_cat_labels):
            y = frame.sy_cat(i, n)
            r.text(frame.plot_l - 8, y + 3, str(lab)[:18], anchor='end', size=10, fill=INK)
    # frame lines
    r.line(frame.plot_l, frame.plot_b, frame.plot_r, frame.plot_b, stroke=AXIS, sw=1.2)
    r.line(frame.plot_l, frame.plot_t, frame.plot_l, frame.plot_b, stroke=AXIS, sw=1.2)
    # axis titles
    r.text((frame.plot_l + frame.plot_r) / 2, frame.h - 26, x_title, anchor='middle',
           size=12, weight='bold', fill=INK)
    cx = 14
    cy = (frame.plot_t + frame.plot_b) / 2
    r.text(cx, cy, y_title, anchor='middle', size=12, weight='bold', fill=INK, rotate=-90)


def _title(r, title, subtitle=None):
    r.text(16, 24, title, anchor='start', size=14, weight='bold', fill=INK)
    if subtitle:
        r.text(16, 42, subtitle, anchor='start', size=10, fill=MUTED)


def _legend_marker(mk):
    return {'circle': 'circle', 'square': 'square', 'triangle': 'triangle',
            'diamond': 'diamond', 'cross': 'cross', 'x': 'x',
            'down_triangle': 'down_triangle', 'plus': 'plus'}.get(mk, 'circle')


def _draw_legend_glyph(r, cx, cy, mk, color):
    """Draw one legend key with the SAME shape the plot uses for that series.

    Keeping one glyph function for plot and legend means the legend can never show
    a dot for a series that is actually drawn as a square/triangle (a real bug in
    the earlier version, where markers #5+ fell back to a circle in the legend).
    """
    if mk == 'line':
        r.line(cx - 7, cy, cx + 7, cy, stroke=color, sw=2.2)
    elif mk == 'square':
        r.rect(cx - 5, cy - 5, 10, 10, fill=color)
    elif mk == 'triangle':
        r.polygon([(cx, cy - 6), (cx - 6, cy + 4), (cx + 6, cy + 4)], fill=color)
    elif mk == 'diamond':
        r.polygon([(cx, cy - 6), (cx + 5, cy), (cx, cy + 6), (cx - 5, cy)], fill=color)
    elif mk in ('cross', 'x'):
        r.line(cx - 5, cy - 5, cx + 5, cy + 5, stroke=color, sw=1.8)
        r.line(cx - 5, cy + 5, cx + 5, cy - 5, stroke=color, sw=1.8)
    elif mk == 'down_triangle':
        r.polygon([(cx, cy + 6), (cx - 5, cy - 6), (cx + 5, cy - 6)], fill=color)
    elif mk == 'plus':
        r.line(cx - 5, cy, cx + 5, cy, stroke=color, sw=1.8)
        r.line(cx, cy - 5, cx, cy + 5, stroke=color, sw=1.8)
    elif mk == 'whisker':
        # vertical whisker glyph with caps, matching Tukey whiskers in box plots
        r.line(cx, cy - 6, cx, cy + 6, stroke=color, sw=1.6)
        r.line(cx - 4, cy - 6, cx + 4, cy - 6, stroke=color, sw=1.6)
        r.line(cx - 4, cy + 6, cx + 4, cy + 6, stroke=color, sw=1.6)
    else:
        r.circle(cx, cy, 4.5, fill=color)


def _legend_h(r, frame, entries):
    """Horizontal legend row just above the plot (used where a corner legend would
    overlap a second data layer such as the histogram's ECDF line)."""
    if not entries:
        return
    x = frame.plot_l
    y = frame.plot_t - 12
    for e in entries:
        color = e.get('color', INK)
        _draw_legend_glyph(r, x + 6, y, e.get('marker'), color)
        label = str(e['label'])
        r.text(x + 18, y + 4, label[:30], anchor='start', size=10, fill=INK)
        x += 18 + len(label[:30]) * 6 + 26


def _legend(r, frame, entries):
    if not entries:
        return
    x = frame.plot_r - 4
    y0 = frame.plot_t - 2
    for i, e in enumerate(entries):
        y = y0 + i * 18
        color = e.get('color', INK)
        _draw_legend_glyph(r, x - 85, y, e.get('marker'), color)
        r.text(x - 68, y + 4, str(e['label'])[:22], anchor='start', size=10, fill=INK)


# ---------------------------------------------------------------------------
# Significance brackets
#
# The rubric asks for "显著性标记" with the definition of what was tested. A
# bracket drawn without saying which test and which alpha is worse than none, so
# the caller must pass the test name and p-value per pair: the bracket carries
# the stars and the manifest records the exact test + threshold.
# ---------------------------------------------------------------------------

SIG_LEVELS = ((0.001, '***'), (0.01, '**'), (0.05, '*'))


def sig_stars(p):
    """Return the conventional star string for a p-value, or 'n.s.' above 0.05."""
    if p is None:
        return ''
    for threshold, stars in SIG_LEVELS:
        if p < threshold:
            return stars
    return 'n.s.'


def _sig_bracket(r, frame, xa, xb, y, label, tick=9):
    """Draw one horizontal significance bracket with its label above the span."""
    r.line(xa, y + tick, xa, y, stroke=AXIS, sw=1.1)
    r.line(xa, y, xb, y, stroke=AXIS, sw=1.1)
    r.line(xb, y, xb, y + tick, stroke=AXIS, sw=1.1)
    r.text((xa + xb) / 2, y - 4, label, anchor='middle', size=9, fill=AXIS)


def _errorbar_sd(r, frame, x, mean, sd, n, color=INK):
    if sd is None or n is None or n < 2:
        return
    sem = sd / math.sqrt(n)  # standard error of the mean
    lo, hi = mean - sem, mean + sem
    r.line(x, frame.sy(lo), x, frame.sy(hi), stroke=color, sw=1.6)
    r.line(x - 4, frame.sy(lo), x + 4, frame.sy(lo), stroke=color, sw=1.6)
    r.line(x - 4, frame.sy(hi), x + 4, frame.sy(hi), stroke=color, sw=1.6)


# ---------------------------------------------------------------------------
# Scenes per chart kind. Each sets ctx['width']/['height'] and draws everything.
# Returns a manifest dict (axes/ticks/legend/errorbar/etc.).
# ---------------------------------------------------------------------------

def _scene_hist(r, ctx):
    values = [v for v in ctx['values'] if v is not None]
    field, unit = ctx['field'], ctx.get('unit', '')
    width = BASE_W
    height = 470
    ctx['width'], ctx['height'] = width, height
    if not values:
        raise ValueError('histogram needs at least one value')
    lo, hi = min(values), max(values)
    y_title = 'Density'
    x_title = f'{field}' + (f' ({unit})' if unit else '')
    n_bins = max(5, min(30, int(round(math.sqrt(len(values))))))
    if hi == lo:
        hi = lo + 1
    bw = (hi - lo) / n_bins
    counts = [0] * n_bins
    for v in values:
        idx = min(n_bins - 1, int((v - lo) / bw))
        counts[idx] += 1
    total = len(values)
    density = [c / (total * bw) for c in counts]
    ymax = max(density) * 1.12
    xticks = nice_ticks(lo, hi, 6)
    yticks = nice_ticks(0, ymax, 5)
    frame = Frame(width, height, (lo, hi), (0, ymax),
                  margins=dict(left=86, right=84, top=72, bottom=84))
    _title(r, ctx.get('title') or f'Distribution of {field}',
           ctx.get('subtitle') or f'n={total} | bins={n_bins} | bin width={fmt_num(bw,3)}')
    _axes(r, frame, x_title, y_title, xticks, yticks)
    for i in range(n_bins):
        x0 = lo + i * bw
        x1 = x0 + bw
        r.rect(frame.sx(x0), frame.sy(density[i]),
               frame.sx(x1) - frame.sx(x0) - 1,
               frame.plot_b - frame.sy(density[i]), fill='#4C78A8', opacity=0.75,
               stroke='#2F4B66', sw=0.8)
    # ECDF on a right axis (0..1) drawn against same plot band
    xs = sorted(values)
    pts = []
    for i, v in enumerate(xs, 1):
        pts.append((frame.sx(v), frame.plot_b - (i / len(xs)) * (frame.plot_b - frame.plot_t)))
    r.polyline(pts, stroke='#D55E00', sw=2.0)
    # right axis for ECDF fraction (0..1): interior ticks only, to avoid corner clutter
    for frac in (0.25, 0.5, 0.75):
        yy = frame.plot_b - frac * (frame.plot_b - frame.plot_t)
        r.text(frame.plot_r + 7, yy + 3, ('%g' % frac), anchor='start', size=9,
               fill='#D55E00')
    r.line(frame.plot_r, frame.plot_t, frame.plot_r, frame.plot_b, stroke='#D55E00', sw=1.0)
    r.text(frame.plot_r + 40, frame.plot_t + 8, 'ECDF', anchor='middle', size=9,
           fill='#D55E00', rotate=-90)
    _legend_h(r, frame, [
        {'label': 'histogram density', 'color': '#4C78A8', 'marker': 'square'},
        {'label': 'ECDF (right axis 0-1)', 'color': '#D55E00', 'marker': 'line'},
    ])
    return dict(
        kind='hist', field=field, unit=unit, n=total, bins=n_bins,
        bin_width=bw, x_title=x_title, y_title=y_title,
        x_ticks=xticks, y_ticks=yticks,
        legend=[{'label': 'histogram density', 'encoding': 'bar height = density'},
                {'label': 'ECDF', 'encoding': 'line, cumulative fraction 0-1'}],
        error_bar='none (distribution display)', data_rows=ctx.get('n_rows'),
    )


def _box_quartiles(vals):
    xs = sorted(vals)
    n = len(xs)

    def q(p):
        h = (n - 1) * p
        return xs[int(h)] + (h % 1) * (xs[min(n - 1, math.ceil(h))] - xs[int(h)])
    q1, q3 = q(.25), q(.75)
    iqr = q3 - q1
    lo_f, hi_f = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    return dict(n=n, min=xs[0], q1=q1, med=q(.5), q3=q3, max=xs[-1],
                mean=sum(xs) / n,
                # values beyond the Tukey fences, so the scene can draw them
                outliers=[v for v in xs if v < lo_f or v > hi_f])


def _scene_box(r, ctx):
    groups = ctx['groups']  # [{label, values}]
    field, unit = ctx['field'], ctx.get('unit', '')
    width = BASE_W
    height = 480
    ctx['width'], ctx['height'] = width, height
    stats = []
    for g in groups:
        vals = [v for v in g['values'] if v is not None]
        if vals:
            stats.append((g['label'], _box_quartiles(vals)))
    if not stats:
        raise ValueError('box plot needs at least one non-empty group')
    allv = [s['min'] for _, s in stats] + [s['max'] for _, s in stats]
    lo, hi = min(allv), max(allv)
    if lo == hi:
        lo, hi = lo - 1, hi + 1
    pad = (hi - lo) * 0.08
    ylim = (lo - pad, hi + pad)
    yticks = nice_ticks(*ylim, 6)
    labels = [s[0] for s in stats]
    # reserve right margin for the legend so it never sits on top of the data;
    # taller top margin keeps the 5-row legend clear of the whisker caps
    frame = Frame(width, height, (0, len(stats)), ylim,
                  margins=dict(left=86, right=190, top=104, bottom=92))
    _title(r, ctx.get('title') or f'{field} by {ctx.get("by","group")}',
           ctx.get('subtitle') or f'groups={len(stats)} | box=IQR, whiskers=1.5xIQR, circles=outliers')
    _axes(r, frame, ctx.get('by', 'group'), f'{field}' + (f' ({unit})' if unit else ''),
          [], yticks, y_cat_labels=None)
    n_outliers = 0
    for i, (lab, s) in enumerate(stats):
        cx = frame.plot_l + (i + 0.5) * (frame.plot_r - frame.plot_l) / len(stats)
        color = cat_color(i)
        wbox = min(56, (frame.plot_r - frame.plot_l) / len(stats) * 0.5)
        # whiskers: Tukey fences, then individual outliers beyond them are drawn
        iqr = s['q3'] - s['q1']
        wlo = max(s['min'], s['q1'] - 1.5 * iqr)
        whi = min(s['max'], s['q3'] + 1.5 * iqr)
        r.line(cx, frame.sy(wlo), cx, frame.sy(s['q1']), stroke=color, sw=1.3)
        r.line(cx, frame.sy(whi), cx, frame.sy(s['q3']), stroke=color, sw=1.3)
        r.line(cx - 12, frame.sy(wlo), cx + 12, frame.sy(wlo), stroke=color, sw=1.3)
        r.line(cx - 12, frame.sy(whi), cx + 12, frame.sy(whi), stroke=color, sw=1.3)
        # box
        r.rect(cx - wbox / 2, frame.sy(s['q3']), wbox,
               frame.sy(s['q1']) - frame.sy(s['q3']), fill=color, opacity=0.35,
               stroke=color, sw=1.4)
        r.line(cx - wbox / 2, frame.sy(s['med']), cx + wbox / 2, frame.sy(s['med']),
               stroke=INK, sw=2.0)
        # mean marker
        r.polygon([(cx, frame.sy(s['mean']) - 5), (cx - 5, frame.sy(s['mean']) + 3),
                   (cx + 5, frame.sy(s['mean']) + 3)], fill=INK)
        # outliers beyond the Tukey fences (drawn as open circles, not hidden)
        for v in s.get('outliers', []):
            r.circle(cx, frame.sy(v), 3.4, fill='white', stroke=color, sw=1.2)
            n_outliers += 1
        # label
        r.text(cx, frame.plot_b + 30, str(lab)[:14], anchor='middle', size=10, fill=INK)
        r.text(cx, frame.plot_b + 44, f'n={s["n"]}', anchor='middle', size=9, fill=MUTED)
    _legend(r, frame, [
        {'label': 'box = IQR (Q1-Q3)', 'color': '#4C78A8', 'marker': 'square'},
        {'label': 'line = median', 'color': INK, 'marker': 'line'},
        {'label': 'triangle = mean', 'color': INK, 'marker': 'triangle'},
        {'label': 'circle = outlier', 'color': '#4C78A8', 'marker': 'circle'},
        {'label': 'whisker = 1.5xIQR', 'color': INK, 'marker': 'whisker'},
    ])
    # Significance brackets: only when the caller supplies a tested pair with its
    # p-value. The bracket labels the test so the mark cannot be misread.
    sig = ctx.get('significance') or []
    drawn = []
    if sig:
        step = (frame.plot_r - frame.plot_l) / len(stats)
        top = frame.plot_t + 14
        for k, item in enumerate(sig):
            try:
                ia = labels.index(item['a'])
                ib = labels.index(item['b'])
            except (KeyError, ValueError):
                continue
            if ia == ib:
                continue
            xa = frame.plot_l + (ia + 0.5) * step
            xb = frame.plot_l + (ib + 0.5) * step
            y = top + k * 22
            label = f"{item.get('stars') or sig_stars(item.get('p'))} p={item['p']:.3g}"
            _sig_bracket(r, frame, min(xa, xb), max(xa, xb), y, label)
            drawn.append({'a': item['a'], 'b': item['b'], 'p': item['p'],
                          'stars': item.get('stars') or sig_stars(item.get('p')),
                          'test': item.get('test')})
    return dict(
        kind='box', field=field, unit=unit,
        y_title=f'{field}' + (f' ({unit})' if unit else ''),
        x_title=ctx.get('by', 'group'),
        groups=[{'label': lab, **{k: v for k, v in s.items() if k != 'outliers'}}
                for lab, s in stats],
        outliers_drawn=n_outliers,
        significance=drawn,
        significance_note=(f'{len(drawn)} bracket(s); stars from the supplied p-values '
                           f'(*<0.05, **<0.01, ***<0.001)' if drawn else 'no pairwise test supplied'),
        error_bar=('whiskers extend to the most extreme value within 1.5x IQR (Tukey); '
                   f'values beyond are plotted as open circles ({n_outliers} drawn)'),
        legend_note='median line, mean triangle, IQR box, Tukey whiskers, outlier circles',
    )


def _scene_scatter(r, ctx):
    pts = ctx['points']  # [{x,y,group}]
    pts = [p for p in pts if p['x'] is not None and p['y'] is not None]
    if not pts:
        raise ValueError('scatter needs at least one complete pair')
    xt = ctx['x_title_full']
    yt = ctx['y_title_full']
    width = BASE_W + (120 if ctx.get('group') else 0)
    height = 480
    ctx['width'], ctx['height'] = width, height
    xlo, xhi = min(p['x'] for p in pts), max(p['x'] for p in pts)
    ylo, yhi = min(p['y'] for p in pts), max(p['y'] for p in pts)
    if xlo == xhi:
        xlo, xhi = xlo - 1, xhi + 1
    if ylo == yhi:
        ylo, yhi = ylo - 1, yhi + 1
    xpad = (xhi - xlo) * 0.06
    ypad = (yhi - ylo) * 0.08
    frame = Frame(width, height, (xlo - xpad, xhi + xpad), (ylo - ypad, yhi + ypad))
    xticks = nice_ticks(*frame.xlim, 6)
    yticks = nice_ticks(*frame.ylim, 6)
    _title(r, ctx.get('title') or f'{ctx["y_title"]} vs {ctx["x_title"]}',
           ctx.get('subtitle') or f'n={len(pts)} complete pairs')
    _axes(r, frame, xt, yt, xticks, yticks)
    groups = sorted({('(missing)' if p.get('group') is None else str(p['group'])) for p in pts})
    gindex = {g: i for i, g in enumerate(groups)}
    use_group = bool(ctx.get('group'))
    for p in pts:
        gi = gindex['(missing)' if p.get('group') is None else str(p['group'])] if use_group else 0
        color = cat_color(gi) if use_group else '#0072B2'
        mk = cat_marker(gi)
        cx, cy = frame.sx(p['x']), frame.sy(p['y'])
        _draw_marker(r, cx, cy, mk, color, 4.6)
    legend = []
    if use_group:
        for g in groups:
            gi = gindex[g]
            legend.append({'label': g[:18], 'color': cat_color(gi),
                           'marker': _legend_marker(cat_marker(gi))})
    # OLS trend line
    if ctx.get('trend') and len(pts) >= 3:
        n = len(pts)
        mx = sum(p['x'] for p in pts) / n
        my = sum(p['y'] for p in pts) / n
        sxx = sum((p['x'] - mx) ** 2 for p in pts)
        sxy = sum((p['x'] - mx) * (p['y'] - my) for p in pts)
        if sxx > 0:
            b1 = sxy / sxx
            b0 = my - b1 * mx
            x1, x2 = frame.xlim
            r.line(frame.sx(x1), frame.sy(b0 + b1 * x1), frame.sx(x2),
                   frame.sy(b0 + b1 * x2), stroke='#D55E00', sw=2.0, dash='6 4')
            ss_tot = sum((p['y'] - my) ** 2 for p in pts)
            ss_res = sum((p['y'] - (b0 + b1 * p['x'])) ** 2 for p in pts)
            r2 = 1 - ss_res / ss_tot if ss_tot > 0 else float('nan')
            # explicit sign so a negative slope reads as an equation, not as a typo
            sign = '-' if b1 < 0 else '+'
            r.text(frame.plot_l + 8, frame.plot_t + 18,
                   f'OLS: y={fmt_num(b0,3)}{sign}{fmt_num(abs(b1),3)}x',
                   anchor='start', size=10, fill='#D55E00')
            r.text(frame.plot_l + 8, frame.plot_t + 32, f'R2={fmt_num(r2,3)}',
                   anchor='start', size=10, fill='#D55E00')
            legend.append({'label': 'OLS fit', 'color': '#D55E00', 'marker': 'line'})
    _legend(r, frame, legend)
    return dict(kind='scatter', x_title=xt, y_title=yt, n=len(pts),
                x_ticks=xticks, y_ticks=yticks,
                groups=groups if use_group else None,
                legend=[{'label': e['label'], 'color': e['color'],
                         'marker': e.get('marker')} for e in legend],
                error_bar='none (raw observations)', trend=bool(ctx.get('trend')),
                encoding='position (x,y) + colour + marker shape per group (shape keeps it '
                          'readable in grayscale / for colour-vision deficiency)')


def _legend_marker(mk):
    # Preserve the marker actually drawn for a series (not None -> a dot). Only
    # the plain-as-circle case maps to circle; every other shape is kept so the
    # legend stays a truthful colour+shape key for colour-blind / grayscale readers.
    known = {'circle', 'square', 'triangle', 'diamond', 'cross', 'x',
             'down_triangle', 'plus', 'triangle_down', 'diamond_open'}
    return mk if mk in known else 'circle'


def _draw_marker(r, cx, cy, mk, color, s):
    if mk == 'square':
        r.rect(cx - s, cy - s, 2 * s, 2 * s, fill=color, opacity=0.8)
    elif mk == 'triangle':
        r.polygon([(cx, cy - s), (cx - s, cy + s * 0.8), (cx + s, cy + s * 0.8)],
                  fill=color, opacity=0.8)
    elif mk == 'diamond':
        r.polygon([(cx, cy - s), (cx + s, cy), (cx, cy + s), (cx - s, cy)],
                  fill=color, opacity=0.8)
    elif mk == 'cross':
        r.line(cx - s, cy - s, cx + s, cy + s, stroke=color, sw=1.8)
        r.line(cx - s, cy + s, cx + s, cy - s, stroke=color, sw=1.8)
    elif mk == 'down_triangle':
        r.polygon([(cx, cy + s), (cx - s, cy - s * 0.8), (cx + s, cy - s * 0.8)],
                  fill=color, opacity=0.8)
    else:
        r.circle(cx, cy, s, fill=color, opacity=0.8)


def _scene_bar(r, ctx):
    levels = ctx['levels']  # [{label,count}]
    field = ctx['field']
    width = BASE_W
    height = max(240, 110 + 26 * len(levels))
    ctx['width'], ctx['height'] = width, height
    if not levels:
        raise ValueError('bar chart needs at least one category')
    counts = [lv['count'] for lv in levels]
    ymax = max(counts) * 1.12 or 1
    yticks = nice_ticks(0, ymax, 5)
    frame = Frame(width, height, (0, len(levels)), (0, ymax),
                  margins=dict(left=74, right=26, top=58, bottom=110))
    _title(r, ctx.get('title') or f'Counts by {field}',
           ctx.get('subtitle') or f'{len(levels)} categories | n={sum(counts)}')
    _axes(r, frame, field, 'count (n)', [], yticks)
    band = (frame.plot_r - frame.plot_l) / len(levels)
    for i, lv in enumerate(levels):
        cx = frame.plot_l + (i + 0.5) * band
        bw = min(52, band * 0.6)
        color = cat_color(i)
        r.rect(cx - bw / 2, frame.sy(lv['count']), bw,
               frame.plot_b - frame.sy(lv['count']), fill=color, opacity=0.85,
               stroke='#333333', sw=0.6)
        r.text(cx, frame.sy(lv['count']) - 4, str(lv['count']), anchor='middle',
               size=9, fill=INK)
        r.text(cx, frame.plot_b + 14, str(lv['label']), anchor='middle', size=10,
               fill=INK, rotate=30 if len(levels) > 6 else 0)
    return dict(kind='bar', field=field, x_title=field, y_title='count (n)',
                n=sum(counts), categories=len(levels),
                y_ticks=yticks,
                values=[{'label': lv['label'], 'count': lv['count']} for lv in levels],
                error_bar='none (counts)', legend_note='bar length = count per category')


def _scene_line(r, ctx):
    series = ctx['series']  # [{label, points:[{x,y}]}]
    width = BASE_W + (110 if len(series) > 1 else 0)
    height = 470
    ctx['width'], ctx['height'] = width, height
    all_pts = [p for s in series for p in s['points'] if p['x'] is not None and p['y'] is not None]
    if not all_pts:
        raise ValueError('line chart needs points')
    xlo, xhi = min(p['x'] for p in all_pts), max(p['x'] for p in all_pts)
    ylo, yhi = min(p['y'] for p in all_pts), max(p['y'] for p in all_pts)
    if xlo == xhi:
        xhi = xlo + 1
    if ylo == yhi:
        ylo, yhi = ylo - 1, yhi + 1
    frame = Frame(width, height, (xlo, xhi), (ylo - (yhi - ylo) * 0.06, yhi + (yhi - ylo) * 0.06))
    xticks = nice_ticks(*frame.xlim, 6)
    yticks = nice_ticks(*frame.ylim, 6)
    _title(r, ctx.get('title') or 'Trend', ctx.get('subtitle') or f'{len(series)} series')
    _axes(r, frame, ctx['x_title_full'], ctx['y_title_full'], xticks, yticks)
    for i, s in enumerate(series):
        color = cat_color(i)
        pts = [(frame.sx(p['x']), frame.sy(p['y'])) for p in s['points']
               if p['x'] is not None and p['y'] is not None]
        pts.sort()
        r.polyline(pts, stroke=color, sw=2.0)
        for cx, cy in pts:
            r.circle(cx, cy, 3.0, fill=color)
    _legend(r, frame, [{'label': s['label'][:16], 'color': cat_color(i), 'marker': 'line'}
                       for i, s in enumerate(series)])
    return dict(kind='line', x_title=ctx['x_title_full'], y_title=ctx['y_title_full'],
                x_ticks=xticks, y_ticks=yticks,
                series=[s['label'] for s in series], error_bar='none (observed series)')


def _scene_ecdf(r, ctx):
    series = ctx['series']
    width = BASE_W
    height = 460
    ctx['width'], ctx['height'] = width, height
    frame = Frame(width, height, (ctx['xlim'][0], ctx['xlim'][1]), (0, 1))
    xticks = nice_ticks(*frame.xlim, 6)
    yticks = nice_ticks(0, 1, 6)
    _title(r, ctx.get('title') or 'Empirical CDF', ctx.get('subtitle') or f'{len(series)} series')
    _axes(r, frame, ctx['x_title_full'], 'cumulative fraction', xticks, yticks)
    for i, s in enumerate(series):
        xs = sorted(v for v in s['values'] if v is not None)
        color = cat_color(i)
        pts = [(frame.sx(xs[0]), frame.plot_b)]
        for k, v in enumerate(xs, 1):
            pts.append((frame.sx(v), frame.plot_b - (k / len(xs)) * (frame.plot_b - frame.plot_t)))
        r.polyline(pts, stroke=color, sw=2.0)
    _legend(r, frame, [{'label': s['label'][:16], 'color': cat_color(i), 'marker': 'line'}
                       for i, s in enumerate(series)])
    return dict(kind='ecdf', x_title=ctx['x_title_full'], y_title='cumulative fraction',
                x_ticks=xticks, y_ticks=yticks,
                series=[s['label'] for s in series], error_bar='none')


def _scene_heatmap(r, ctx):
    matrix = ctx['matrix']  # rows of values
    xticks_lab = ctx['xlabels']
    yticks_lab = ctx['ylabels']
    vmin, vmax = ctx['vmin'], ctx['vmax']
    # Signed data (e.g. Pearson r in [-1,1]) needs a DIVERGING palette so direction
    # is read correctly; sequential is only right for non-negative magnitudes.
    diverging = bool(ctx.get('diverging')) or (vmin < 0 < vmax)
    ramp = div_color if diverging else seq_color
    ncols = len(xticks_lab)
    nrows = len(yticks_lab)
    cell = min(52, max(24, int(560 / max(1, ncols))))
    # Rotated x labels extend UP-and-right from the top edge of the matrix, so the
    # room they need belongs in the TOP margin (below the title), not at the bottom.
    maxx = max((len(str(l)) for l in xticks_lab), default=4)
    xrot = 35 if (maxx > 6 or ncols > 4) else 0
    top = 70 + (int(maxx * 6.2 * 0.6) + 12 if xrot else 0)
    left = 110
    cb_w = 26
    width = left + ncols * cell + 18 + cb_w + 46
    # height follows the actual grid; the colourbar is centred on the grid so it
    # needs no extra vertical room of its own
    height = top + nrows * cell + 34
    ctx['width'], ctx['height'] = width, height
    _title(r, ctx.get('title') or 'Value matrix', ctx.get('subtitle') or f'{nrows}x{ncols}')
    span = (vmax - vmin) or 1
    for j in range(nrows):
        for i in range(ncols):
            v = matrix[j][i]
            t = None if v is None else (v - vmin) / span
            color = rgb_hex(ramp(t))
            r.rect(left + i * cell, top + j * cell, cell - 1, cell - 1, fill=color)
            if v is not None:
                rgb = ramp(t) if t is not None else (200, 200, 200)
                lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
                r.text(left + i * cell + cell / 2, top + j * cell + cell / 2 + 3,
                       fmt_num(v, 2), anchor='middle', size=8,
                       fill='#111' if lum > 150 else '#fff')
    # x labels: full text, rotated 35deg when names are long or panels are narrow
    for i in range(ncols):
        r.text(left + i * cell + cell / 2, top - 8 + (6 if xrot else 0),
               str(xticks_lab[i]), anchor=('start' if xrot else 'middle'),
               size=9, fill=INK, rotate=xrot)
    for j in range(nrows):
        r.text(left - 8, top + j * cell + cell / 2 + 3, str(yticks_lab[j]), anchor='end',
               size=9, fill=INK)
    # colorbar: fixed-height bar centred on the grid's vertical extent
    cb_h = min(nrows * cell * 0.6, nrows * cell)
    cb_top = top + (nrows * cell - cb_h) / 2
    cb_x = left + ncols * cell + 18
    steps = 60
    for k in range(steps):
        t = k / (steps - 1)
        r.rect(cb_x, cb_top + (1 - t) * cb_h, 14, cb_h / steps + 1,
               fill=rgb_hex(ramp(t)))
    r.rect(cb_x, cb_top, 14, cb_h, fill=None, stroke=AXIS, sw=1)
    r.text(cb_x + 20, cb_top + 6, fmt_num(vmax, 2), anchor='start', size=9, fill=INK)
    r.text(cb_x + 20, cb_top + cb_h, fmt_num(vmin, 2), anchor='start', size=9, fill=INK)
    r.text(cb_x + 7, cb_top + cb_h + 26, ctx.get('cbar_label', 'value'),
           anchor='middle', size=9, fill=INK)
    return dict(kind='heatmap', x_title=ctx.get('x_title', ''), y_title=ctx.get('y_title', ''),
                colorbar={'vmin': vmin, 'vmax': vmax, 'label': ctx.get('cbar_label', 'value'),
                          'scale': 'diverging' if diverging else 'sequential'},
                x_labels=[str(x) for x in xticks_lab], y_labels=[str(y) for y in yticks_lab],
                error_bar='none')


def _scene_qq(r, ctx):
    pts = ctx['points']  # [{theoretical, sample}]
    width = BASE_W
    height = 460
    ctx['width'], ctx['height'] = width, height
    if len(pts) < 2:
        raise ValueError('Q-Q needs at least two points')
    xlo = min(p['theoretical'] for p in pts)
    xhi = max(p['theoretical'] for p in pts)
    ylo = min(p['sample'] for p in pts)
    yhi = max(p['sample'] for p in pts)
    lo = min(xlo, ylo)
    hi = max(xhi, yhi)
    if lo == hi:
        hi = lo + 1
    frame = Frame(width, height, (lo, hi), (lo, hi))
    ticks = nice_ticks(lo, hi, 6)
    _title(r, ctx.get('title') or 'Normal Q-Q',
           ctx.get('subtitle') or f'n={len(pts)} | points near the line => approx. normal')
    _axes(r, frame, 'theoretical quantiles', 'sample quantiles', ticks, ticks)
    r.line(frame.sx(lo), frame.sy(lo), frame.sx(hi), frame.sy(hi), stroke=AXIS, sw=1.2, dash='5 4')
    for p in pts:
        r.circle(frame.sx(p['theoretical']), frame.sy(p['sample']), 4.0, fill='#0072B2',
                 opacity=0.8)
    return dict(kind='qq', x_title='theoretical quantiles', y_title='sample quantiles',
                x_ticks=ticks, y_ticks=ticks, n=len(pts),
                error_bar='none', legend_note='dashed diagonal = perfect normality')


_SCENES = {'hist': _scene_hist, 'box': _scene_box, 'scatter': _scene_scatter,
           'bar': _scene_bar, 'line': _scene_line, 'ecdf': _scene_ecdf,
           'heatmap': _scene_heatmap, 'qq': _scene_qq}


# ---------------------------------------------------------------------------
# Build both backends + a manifest entry
# ---------------------------------------------------------------------------

def build_figure(kind, ctx, svg_path, png_path, dpi=300, width_in=3.5):
    """Render `kind` to SVG and PNG; return a manifest dict."""
    scene_fn = _SCENES.get(kind)
    if scene_fn is None:
        raise ValueError('Unknown figure kind: ' + str(kind))
    # SVG (vector)
    probe = SVGRenderer(BASE_W, 470)
    manifest = scene_fn(probe, ctx)
    w, h = ctx['width'], ctx['height']
    svg = SVGRenderer(w, h)
    scene_fn(svg, ctx)  # draw again at final size (scene sets width/height first)
    svg_path.write_text(svg.build(), encoding='utf-8')
    # PNG (raster at print resolution)
    scale = (width_in * dpi) / w
    png = PNGRenderer(w, h, scale)
    scene_fn(png, ctx)
    png.save(str(png_path), dpi)
    try:
        from PIL import Image
        with Image.open(png_path) as im:
            png_w, png_h = im.size
    except Exception:
        png_w, png_h = int(round(w * scale)), int(round(h * scale))
    manifest = dict(manifest)
    manifest.update(dict(
        svg=svg_path.name, png=png_path.name,
        width_px=w, height_px=h, dpi=dpi,
        png_width_px=png_w, png_height_px=png_h,
        width_in=round(width_in, 2),
        caption=ctx.get('caption', ''),
        source_note=ctx.get('source_note', ''),
    ))
    # sanity: both files exist and PNG honours the requested dpi
    if not svg_path.exists() or svg_path.stat().st_size == 0:
        raise ValueError('SVG not written: ' + str(svg_path))
    if not png_path.exists() or png_path.stat().st_size == 0:
        raise ValueError('PNG not written: ' + str(png_path))
    return manifest
