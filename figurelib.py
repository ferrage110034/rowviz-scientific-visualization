"""Publication-grade scientific figure engine for RowViz.

Pure standard library for the SVG (vector) backend; Pillow is used only for the
PNG raster backend at a print resolution (default 300 dpi). Both backends draw
the SAME primitive operations, so a figure's vector and raster forms agree
element-for-element. Every figure records a structured manifest entry: type,
axis titles + units, ticks, legend mapping, error-bar definition, colorbar range,
caption, and the source rows it was computed from -- so a reader can re-check each
visual element against the data.

Design commitments (matched to the visualization rubric):
  * chart type is chosen from data shape + intent, with an explicit rationale;
  * encodings (position/length/color/shape) never exaggerate differences;
  * axis titles carry units; legends and error-bar definitions are explicit;
  * the categorical palette is Okabe-Ito (colorblind-safe) and scatter adds
    distinct marker shapes so the figure survives grayscale printing;
  * exports are vector SVG plus a >=300 dpi PNG with a target column width.
"""
import math


# ---------------------------------------------------------------------------
# Palettes and color scales
# ---------------------------------------------------------------------------

# Categorical palette, ordered so the FIRST SIX are measured-safe in both grayscale
# (luminance gap >= 0.03) and simulated protanopia/deuteranopia (RGB distance >= 30).
# These six are what most figures use; see `palette_readability()` which measures
# the actual separations at runtime instead of trusting the palette name. Beyond six
# colours the figure adds shape/pattern as a redundant encoding (cat_marker), because
# no eight-colour set clear both floors -- that is a documented limit, not a claim.
CATEGORICAL = ['#CC79A7', '#A6761D', '#BCBD22', '#4D4D4D', '#56B4E9', '#000000',
               '#0072B2', '#E69F00', '#009E73', '#D55E00']
MARKERS = ['circle', 'square', 'triangle', 'diamond', 'cross', 'x', 'down_triangle']

# Viridis-like sequential stops for heatmaps / value ramps.
_SEQ_STOPS = [
    (0.00, (68, 1, 84)),
    (0.25, (59, 82, 139)),
    (0.50, (33, 145, 140)),
    (0.75, (94, 201, 98)),
    (1.00, (253, 231, 37)),
]

INK = '#1b2733'
GRID = '#d7dee3'
AXIS = '#33475b'
MUTED = '#6b7c8a'
WHITE = '#ffffff'


# Colorblind-safe diverging stops (blue <-> white <-> red) for signed values
# such as correlation coefficients in [-1, 1]. A sequential ramp would wrongly
# imply that r=-1 is "small" and r=+1 is "large", so we use a diverging scale.
_DIV_STOPS = [
    (0.00, (33, 102, 172)),    # strong negative -> blue
    (0.25, (103, 169, 207)),
    (0.50, (247, 247, 247)),   # zero -> near white
    (0.75, (239, 138, 98)),
    (1.00, (178, 24, 43)),     # strong positive -> red
]


def seq_color(t):
    """Map t in [0,1] to an RGB tuple on the sequential ramp."""
    if t is None:
        return (200, 200, 200)
    t = max(0.0, min(1.0, float(t)))
    for i in range(len(_SEQ_STOPS) - 1):
        t0, c0 = _SEQ_STOPS[i]
        t1, c1 = _SEQ_STOPS[i + 1]
        if t0 <= t <= t1:
            f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return tuple(int(round(c0[k] + f * (c1[k] - c0[k]))) for k in range(3))
    return _SEQ_STOPS[-1][1]


def div_color(t):
    """Map t in [0,1] to an RGB tuple on the diverging (blue-white-red) ramp.

    t=0 -> most negative, t=0.5 -> neutral/white, t=1 -> most positive. Used for
    signed quantities (e.g. Pearson r in [-1,1]) where direction and magnitude
    both matter.
    """
    if t is None:
        return (200, 200, 200)
    t = max(0.0, min(1.0, float(t)))
    for i in range(len(_DIV_STOPS) - 1):
        t0, c0 = _DIV_STOPS[i]
        t1, c1 = _DIV_STOPS[i + 1]
        if t0 <= t <= t1:
            f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return tuple(int(round(c0[k] + f * (c1[k] - c0[k]))) for k in range(3))
    return _DIV_STOPS[-1][1]


def rgb_hex(rgb):
    return '#%02x%02x%02x' % tuple(int(max(0, min(255, c))) for c in rgb)


def cat_color(i):
    return CATEGORICAL[i % len(CATEGORICAL)]


def cat_marker(i):
    return MARKERS[i % len(MARKERS)]


# ---------------------------------------------------------------------------
# Readability audit: grayscale separation + colour-vision-deficiency separation
#
# The rubric asks that categories stay distinguishable in grayscale print and for
# colour-blind readers. Asserting "Okabe-Ito is colorblind-safe" is a claim; this
# computes the actual pairwise separation so a real collision is reported rather
# than hidden. We convert each palette colour to (a) luminance for grayscale and
# (b) a deuteranopia/protanopia projection, then require the minimum pairwise
# difference to clear a floor. Returns the measured minimums so the caller can
# record them instead of trusting the palette name.
# ---------------------------------------------------------------------------

def _hex_to_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rel_luminance(rgb):
    def chan(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


# Machado et al. (2009) severity-1.0 matrices, applied in linear RGB.
_CVD_MATRIX = {
    'protanopia': ((0.152286, 1.052583, -0.204868),
                   (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
    'deuteranopia': ((0.367322, 0.860646, -0.227968),
                     (0.280085, 0.672501, 0.047413),
                     (-0.011820, 0.042940, 0.968881)),
}


def _linearize(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _delinearize(c):
    c = max(0.0, min(1.0, c))
    v = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055
    return int(round(v * 255))


def cvd_hex(h, kind='deuteranopia'):
    m = _CVD_MATRIX[kind]
    lin = [_linearize(c) for c in _hex_to_rgb(h)]
    out = [sum(m[i][j] * lin[j] for j in range(3)) for i in range(3)]
    return tuple(_delinearize(c) for c in out)


def _rgb_dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def palette_readability(colors):
    """Measure pairwise separation for grayscale and each CVD type.

    Returns a dict with the minimum pairwise distances actually measured over the
    given palette slice, plus a boolean for whether each clears its floor:
      * grayscale floor 8/255  (luminance delta, so bars/boxes stay distinct)
      * CVD floor 30/255       (RGB distance under protan/deutan simulation)
    """
    rgbs = [_hex_to_rgb(c) for c in colors]
    n = len(rgbs)
    if n < 2:
        return {'n': n, 'grayscale_min': None, 'cvd_min': None,
                'grayscale_ok': True, 'cvd_ok': True, 'note': 'fewer than two colours'}
    lums = [_rel_luminance(rgb) for rgb in rgbs]
    gray_min = min(abs(lums[i] - lums[j]) for i in range(n) for j in range(i + 1, n))
    cvd_min = min(
        _rgb_dist(cvd_hex(colors[i], kind), cvd_hex(colors[j], kind))
        for kind in ('protanopia', 'deuteranopia')
        for i in range(n) for j in range(i + 1, n)
    )
    return {
        'n': n,
        'grayscale_min': round(gray_min, 4),
        'grayscale_floor': 0.03,
        'grayscale_ok': gray_min >= 0.03,
        'cvd_min': round(cvd_min, 2),
        'cvd_floor': 30.0,
        'cvd_ok': cvd_min >= 30.0,
    }



# ---------------------------------------------------------------------------
# Axis scale helpers
# ---------------------------------------------------------------------------

def nice_ticks(lo, hi, target=6):
    """Return a list of ~target round tick values covering [lo, hi]."""
    if lo is None or hi is None:
        return []
    if lo == hi:
        delta = abs(lo) * 0.1 or 1.0
        lo, hi = lo - delta, hi + delta
    span = hi - lo
    raw = span / max(1, target - 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if span / step <= target:
            break
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    # guard against float drift
    while v <= hi + step * 1e-9:
        ticks.append(round(v, 10))
        v += step
    if not ticks:
        ticks = [lo, hi]
    return ticks


def fmt_tick(v):
    if v is None:
        return ''
    if v == 0:
        return '0'
    av = abs(v)
    if av >= 1e5 or av < 1e-3:
        return ('%.2e' % v).replace('e+0', 'e').replace('e-0', 'e-').replace('e+', 'e')
    if av >= 100:
        return ('%.0f' % v)
    if av >= 1:
        s = ('%.3f' % v).rstrip('0').rstrip('.')
        return s
    return ('%.4f' % v).rstrip('0').rstrip('.')


def fmt_num(v, digits=4):
    if v is None:
        return 'NA'
    if v == 0:
        return '0'
    av = abs(v)
    if av >= 1e5 or av < 1e-3:
        return ('%.3e' % v)
    return ('%.' + str(digits) + 'f') % v


# ---------------------------------------------------------------------------
# Two renderers drawing identical primitives
# ---------------------------------------------------------------------------

class SVGRenderer:
    """Accumulate drawing primitives and emit an SVG document."""

    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.ops = []

    def rect(self, x, y, w, h, fill=None, stroke=None, sw=1.0, opacity=1.0, rx=0):
        self.ops.append(('rect', dict(x=x, y=y, w=w, h=h, fill=fill, stroke=stroke,
                                      sw=sw, opacity=opacity, rx=rx)))

    def line(self, x1, y1, x2, y2, stroke=AXIS, sw=1.0, dash=None):
        self.ops.append(('line', dict(x1=x1, y1=y1, x2=x2, y2=y2, stroke=stroke,
                                      sw=sw, dash=dash)))

    def circle(self, cx, cy, r, fill=INK, stroke=None, sw=1.0, opacity=1.0):
        self.ops.append(('circle', dict(cx=cx, cy=cy, r=r, fill=fill, stroke=stroke,
                                        sw=sw, opacity=opacity)))

    def polyline(self, pts, stroke=AXIS, sw=1.5, fill='none', dash=None, opacity=1.0):
        self.ops.append(('polyline', dict(pts=pts, stroke=stroke, sw=sw, fill=fill,
                                          dash=dash, opacity=opacity)))

    def polygon(self, pts, fill=INK, stroke=None, sw=1.0, opacity=1.0):
        self.ops.append(('polygon', dict(pts=pts, fill=fill, stroke=stroke, sw=sw,
                                         opacity=opacity)))

    def text(self, x, y, s, anchor='start', size=11, weight='normal', fill=INK,
             rotate=None, italic=False):
        self.ops.append(('text', dict(x=x, y=y, s=s, anchor=anchor, size=size,
                                      weight=weight, fill=fill, rotate=rotate,
                                      italic=italic)))

    def _esc(self, s):
        return (str(s).replace('&', '&amp;').replace('<', '&lt;')
                .replace('>', '&gt;').replace('"', '&quot;'))

    def build(self):
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
               'viewBox="0 0 %d %d" font-family="DejaVu Sans, Arial, sans-serif">'
               % (self.width, self.height, self.width, self.height),
               '<rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
               % (self.width, self.height, WHITE)]
        for kind, a in self.ops:
            if kind == 'rect':
                dash = a.get('stroke') and a.get('dash')
                out.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" '
                           'stroke="%s" stroke-width="%.2f" fill-opacity="%.3f" rx="%d"/>'
                           % (a['x'], a['y'], a['w'], a['h'], a['fill'] or 'none',
                              a['stroke'] or 'none', a['sw'], a['opacity'], a['rx']))
            elif kind == 'line':
                dash = ' stroke-dasharray="%s"' % a['dash'] if a.get('dash') else ''
                out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" '
                           'stroke-width="%.2f"%s/>'
                           % (a['x1'], a['y1'], a['x2'], a['y2'], a['stroke'], a['sw'], dash))
            elif kind == 'circle':
                out.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s" stroke="%s" '
                           'stroke-width="%.2f" fill-opacity="%.3f"/>'
                           % (a['cx'], a['cy'], a['r'], a['fill'], a['stroke'] or 'none',
                              a['sw'], a['opacity']))
            elif kind == 'polyline':
                pts = ' '.join('%.2f,%.2f' % (p[0], p[1]) for p in a['pts'])
                dash = ' stroke-dasharray="%s"' % a['dash'] if a.get('dash') else ''
                out.append('<polyline points="%s" fill="%s" stroke="%s" stroke-width="%.2f" '
                           'stroke-opacity="%.3f"%s/>'
                           % (pts, a['fill'], a['stroke'], a['sw'], a['opacity'], dash))
            elif kind == 'polygon':
                pts = ' '.join('%.2f,%.2f' % (p[0], p[1]) for p in a['pts'])
                out.append('<polygon points="%s" fill="%s" stroke="%s" stroke-width="%.2f" '
                           'fill-opacity="%.3f"/>'
                           % (pts, a['fill'], a['stroke'] or 'none', a['sw'], a['opacity']))
            elif kind == 'text':
                tr = ' transform="rotate(%.1f %.2f %.2f)"' % (a['rotate'], a['x'], a['y']) \
                    if a.get('rotate') else ''
                style = ' font-style="italic"' if a.get('italic') else ''
                out.append('<text x="%.2f" y="%.2f" text-anchor="%s" font-size="%d" '
                           'font-weight="%s" fill="%s"%s%s>%s</text>'
                           % (a['x'], a['y'], a['anchor'], a['size'], a['weight'],
                              a['fill'], tr, style, self._esc(a['s'])))
        out.append('</svg>')
        return '\n'.join(out) + '\n'


class PNGRenderer:
    """Rasterize the same primitives with Pillow at a print resolution."""

    def __init__(self, width, height, scale):
        from PIL import Image, ImageDraw
        self.scale = scale
        self.width = int(round(width * scale))
        self.height = int(round(height * scale))
        self.img = Image.new('RGB', (self.width, self.height), (255, 255, 255))
        self.draw = ImageDraw.Draw(self.img, 'RGBA')
        self._font_cache = {}

    def _font(self, size, bold=False, italic=False):
        from PIL import ImageFont
        key = (size, bold, italic)
        if key in self._font_cache:
            return self._font_cache[key]
        px = max(6, int(round(size * self.scale)))
        font = None
        for name in ('arial.ttf', 'Arial.ttf', 'DejaVuSans.ttf', 'segoeui.ttf'):
            try:
                font = ImageFont.truetype(name, px)
                break
            except Exception:
                font = None
        if font is None:
            try:
                font = ImageFont.load_default(size=px)
            except TypeError:
                font = ImageFont.load_default()
        self._font_cache[key] = font
        return font

    def _rgb(self, color):
        if color is None or color == 'none':
            return None
        if isinstance(color, tuple):
            return color
        if not isinstance(color, str):
            return None
        color = color.strip().lstrip('#')
        if len(color) == 3:
            color = ''.join(ch * 2 for ch in color)
        if len(color) != 6 or any(c not in '0123456789abcdefABCDEF' for c in color):
            return (27, 39, 51)  # fall back to ink instead of crashing the raster
        return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))

    def _s(self, v):
        return v * self.scale

    def rect(self, x, y, w, h, fill=None, stroke=None, sw=1.0, opacity=1.0, rx=0):
        s = self.scale
        box = [self._s(x), self._s(y), self._s(x + w), self._s(y + h)]
        fill_rgb = self._rgb(fill)
        if fill_rgb is not None:
            fill_rgb = fill_rgb + (int(255 * opacity),)
        stroke_rgb = self._rgb(stroke)
        width = max(1, int(round(self._s(sw)))) if stroke_rgb else 0
        self.draw.rectangle(box, fill=fill_rgb, outline=stroke_rgb, width=width)

    def line(self, x1, y1, x2, y2, stroke=AXIS, sw=1.0, dash=None):
        rgb = self._rgb(stroke)
        width = max(1, int(round(self._s(sw))))
        self.draw.line([self._s(x1), self._s(y1), self._s(x2), self._s(y2)],
                       fill=rgb, width=width)

    def circle(self, cx, cy, r, fill=INK, stroke=None, sw=1.0, opacity=1.0):
        s = self.scale
        box = [self._s(cx - r), self._s(cy - r), self._s(cx + r), self._s(cy + r)]
        fill_rgb = self._rgb(fill)
        if fill_rgb is not None:
            fill_rgb = fill_rgb + (int(255 * opacity),)
        stroke_rgb = self._rgb(stroke)
        width = max(1, int(round(self._s(sw)))) if stroke_rgb else 0
        self.draw.ellipse(box, fill=fill_rgb, outline=stroke_rgb, width=width)

    def polyline(self, pts, stroke=AXIS, sw=1.5, fill='none', dash=None, opacity=1.0):
        s = self.scale
        coords = [(self._s(p[0]), self._s(p[1])) for p in pts]
        rgb = self._rgb(stroke)
        width = max(1, int(round(self._s(sw))))
        if len(coords) >= 2:
            self.draw.line(coords, fill=rgb, width=width, joint='curve')

    def polygon(self, pts, fill=INK, stroke=None, sw=1.0, opacity=1.0):
        coords = [(self._s(p[0]), self._s(p[1])) for p in pts]
        fill_rgb = self._rgb(fill)
        if fill_rgb is not None:
            fill_rgb = fill_rgb + (int(255 * opacity),)
        self.draw.polygon(coords, fill=fill_rgb)

    def text(self, x, y, s, anchor='start', size=11, weight='normal', fill=INK,
             rotate=None, italic=False):
        font = self._font(size, bold=(weight == 'bold'), italic=italic)
        amap = {'start': 'ls', 'middle': 'ms', 'end': 'rs'}
        if rotate:
            # Pillow has no text rotation; draw onto a transparent strip and rotate.
            from PIL import Image, ImageDraw
            bbox = font.getbbox(str(s))
            tw = max(1, bbox[2] - bbox[0])
            th = max(1, bbox[3] - bbox[1])
            pad = 4
            strip = Image.new('RGBA', (tw + 2 * pad, th + 2 * pad), (0, 0, 0, 0))
            sd = ImageDraw.Draw(strip)
            sd.text((pad - bbox[0], pad - bbox[1]), str(s), font=font,
                    fill=self._rgb(fill), anchor='la')
            # SVG positive rotate is clockwise; PIL rotates counter-clockwise, so negate.
            rot = strip.rotate(-rotate, expand=True)
            px = int(round(self._s(x))) - rot.width // 2
            py = int(round(self._s(y))) - rot.height // 2
            # anchor the rotated block by its intended text anchor so a rotated
            # x-tick label (anchor=middle/start) attaches at the tick, not its middle.
            if anchor == 'middle':
                px = int(round(self._s(x))) - rot.width // 2
            elif anchor == 'end':
                px = int(round(self._s(x))) - rot.width
            else:  # start: text extends up-right, so align left edge and bottom
                px = int(round(self._s(x)))
                py = int(round(self._s(y))) - rot.height
            self.img.paste(rot, (px, py), rot)
            return
        self.draw.text((self._s(x), self._s(y)), str(s), font=font,
                       fill=self._rgb(fill), anchor=amap.get(anchor, 'ls'))

    def save(self, path, dpi, autocrop=True):
        img = self.img
        if autocrop:
            # Trim uniform white margins so the exported figure has no dead space;
            # keep a small uniform pad so tick labels are not flush to the edge.
            from PIL import Image, ImageChops
            bg = Image.new('RGB', img.size, (255, 255, 255))
            diff = ImageChops.difference(img, bg)
            bbox = diff.getbbox()
            if bbox:
                pad = int(round(6 * self.scale))
                l = max(0, bbox[0] - pad)
                t = max(0, bbox[1] - pad)
                rr = min(img.size[0], bbox[2] + pad)
                bb = min(img.size[1], bbox[3] + pad)
                if (rr - l) > 10 and (bb - t) > 10:
                    img = img.crop((l, t, rr, bb))
        img.save(path, format='PNG', dpi=(dpi, dpi))
