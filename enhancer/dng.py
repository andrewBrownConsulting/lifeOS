from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np
import tifffile

CFA = 32803
LINEAR_RAW = 34892
COLORS = "RGB"


@dataclass
class RawFrame:
    cfa: np.ndarray
    pattern: str
    black: np.ndarray
    white: float
    orientation: int = 1
    make: str = ""
    model: str = ""
    datetime_original: str = ""
    tags: dict = field(default_factory=dict)
    neutral: tuple = None

    def normalised(self):
        black = np.tile(self.black, (self.cfa.shape[0] // 2, self.cfa.shape[1] // 2))
        return (self.cfa.astype(np.float32) - black) / np.float32(self.white - self.black.mean())


def _value(page, code, default=None):
    tag = page.tags.get(code)
    return default if tag is None else tag.value


def _cfa_page(tif):
    candidates = []
    for page in tif.pages:
        candidates.append(page)
        for sub in getattr(page, "pages", None) or []:
            candidates.append(sub)
    cfa = [p for p in candidates if p.photometric == CFA]
    if not cfa:
        raise ValueError("no CFA image in DNG")
    return max(cfa, key=lambda p: p.shape[0] * p.shape[1])


def _black_tile(page):
    tag = page.tags.get(50714)
    if tag is None:
        return np.zeros((2, 2), np.float32)
    vals = np.atleast_1d(np.array(tag.value, dtype=np.float64))
    if tag.dtype in (5, 10):
        vals = vals[0::2] / vals[1::2]
    rows, cols = _value(page, 50713, (1, 1))
    if vals.size != rows * cols or 2 % rows or 2 % cols:
        return np.full((2, 2), vals.mean(), np.float32)
    return np.tile(vals.reshape(rows, cols), (2 // rows, 2 // cols)).astype(np.float32)


def read_dng(path, trim=True):
    with tifffile.TiffFile(path) as tif:
        ifd0 = tif.pages[0]
        page = _cfa_page(tif)
        cfa = page.asarray()
        pattern_bytes = _value(page, 33422) or _value(ifd0, 33422)
        dims = _value(page, 33421) or _value(ifd0, 33421) or (2, 2)
        if tuple(dims) != (2, 2):
            raise ValueError(f"unsupported CFA repeat {dims}")
        pattern = "".join(COLORS[b] for b in bytes(pattern_bytes))
        white = _value(page, 50717) or _value(ifd0, 50717) or (2 ** page.bitspersample - 1)
        white = float(np.max(np.atleast_1d(white)))
        exif = _value(ifd0, 34665) or {}
        dto = _value(ifd0, 36867) or exif.get("DateTimeOriginal") or _value(ifd0, 306) or ""
        area = _value(page, 50829)
        if area:
            top, left, bottom, right = area
            cfa = cfa[top:bottom, left:right]
        cfa = cfa[: cfa.shape[0] // 2 * 2, : cfa.shape[1] // 2 * 2]
        black = _black_tile(page)
        neutral = _value(page, 50728) or _value(ifd0, 50728)
        if neutral is not None:
            vals = np.atleast_1d(np.array(neutral, dtype=np.float64))
            neutral = tuple(float(x) for x in (vals[0::2] / vals[1::2] if vals.size == 6 else vals))
        return RawFrame(
            cfa=trim_dead_edges(cfa, float(black.min())) if trim else cfa,
            pattern=pattern,
            black=black,
            white=white,
            orientation=int(_value(ifd0, 274, 1)),
            make=str(_value(ifd0, 271, "") or ""),
            model=str(_value(ifd0, 272, "") or ""),
            datetime_original=str(dto),
            tags={c: _value(ifd0, c) for c in (33434, 33437, 34855, 37386) if _value(ifd0, c) is not None},
            neutral=neutral,
        )


def _dead_run(flags):
    live = np.flatnonzero(~flags)
    if live.size == 0:
        return 0
    return (int(live[0]) + 1) // 2 * 2


def dead_edges(cfa, black):
    rows = cfa.max(axis=1) <= black
    cols = cfa.max(axis=0) <= black
    return _dead_run(rows), _dead_run(rows[::-1]), _dead_run(cols), _dead_run(cols[::-1])


def crop(cfa, edges):
    top, bottom, left, right = edges
    if not (top or bottom or left or right):
        return cfa
    return cfa[top:cfa.shape[0] - bottom, left:cfa.shape[1] - right]


def trim_dead_edges(cfa, black):
    return crop(cfa, dead_edges(cfa, black))


def has_signal(frame):
    return bool(frame.cfa.max() > frame.black.min())


def common_dead_edges(frames):
    edges = [dead_edges(f.cfa, float(f.black.min())) for f in frames if has_signal(f)]
    if not edges:
        return (0, 0, 0, 0)
    return tuple(min(e[i] for e in edges) for i in range(4))


def with_margin(edges, margin):
    return tuple(e + margin if e else 0 for e in edges)


def _rationals(values, signed=False, den=1_000_000):
    out = []
    for v in values:
        f = Fraction(float(v)).limit_denominator(den)
        if not signed and f < 0:
            f = Fraction(0)
        out += [f.numerator, f.denominator]
    return out


def _common_tags(*, neutral, color_matrix, illuminant, orientation, make, model, unique_model, datetime_original,
                 extra):
    tags = [
        (271, 2, 0, make or "Unknown", True),
        (272, 2, 0, model or "Unknown", True),
        (274, 3, 1, int(orientation), True),
        (50706, 1, 4, (1, 4, 0, 0), True),
        (50707, 1, 4, (1, 1, 0, 0), True),
        (50708, 2, 0, unique_model, True),
    ]
    if color_matrix is not None:
        flat = [float(x) for row in color_matrix for x in row]
        tags += [(50721, 10, 9, _signed_rationals(flat), True), (50778, 3, 1, int(illuminant), True)]
    if neutral is not None:
        tags.append((50728, 5, 3, _rationals(neutral), True))
    if datetime_original:
        tags += [(306, 2, 0, datetime_original, True), (36867, 2, 0, datetime_original, True)]
    for code, value in (extra or {}).items():
        if code in (33434, 33437, 37386):
            tags.append((code, 5, 1, _rationals([value[0] / value[1]] if isinstance(value, tuple) else [value]), True))
        elif code == 34855:
            tags.append((code, 3, 1, int(value if not isinstance(value, tuple) else value[0]), True))
    return tags


def write_dng(path, cfa16, pattern, *, white=65535, black=0, neutral=None, color_matrix=None, illuminant=21,
              orientation=1, make="", model="", unique_model="photo-enhancer", datetime_original="",
              software="photo-enhancer", extra=None):
    tags = _common_tags(neutral=neutral, color_matrix=color_matrix, illuminant=illuminant, orientation=orientation,
                        make=make, model=model, unique_model=unique_model, datetime_original=datetime_original,
                        extra=extra)
    tags += [
        (33421, 3, 2, (2, 2), True),
        (33422, 1, 4, bytes(COLORS.index(c) for c in pattern), True),
        (50710, 1, 3, (0, 1, 2), True),
        (50711, 3, 1, 1, True),
        (50714, 4, 1, int(black), True),
        (50717, 4, 1, int(white), True),
    ]
    tifffile.imwrite(
        path,
        np.ascontiguousarray(cfa16, dtype=np.uint16),
        photometric=CFA,
        subfiletype=0,
        software=software,
        metadata=None,
        extratags=tags,
    )


def write_linear_dng(path, rgb16, *, neutral=None, color_matrix=None, illuminant=21, orientation=1, make="",
                     model="", unique_model="photo-enhancer", datetime_original="", software="photo-enhancer",
                     extra=None):
    tags = _common_tags(neutral=neutral, color_matrix=color_matrix, illuminant=illuminant, orientation=orientation,
                        make=make, model=model, unique_model=unique_model, datetime_original=datetime_original,
                        extra=extra)
    tags += [(50714, 4, 3, (0, 0, 0), True), (50717, 4, 3, (65535, 65535, 65535), True)]
    tifffile.imwrite(
        path,
        np.ascontiguousarray(rgb16, dtype=np.uint16),
        photometric=LINEAR_RAW,
        planarconfig="contig",
        subfiletype=0,
        software=software,
        metadata=None,
        rowsperstrip=64,
        extratags=tags,
    )


def _signed_rationals(values, den=10000):
    out = []
    for v in values:
        f = Fraction(float(v)).limit_denominator(den)
        out += [f.numerator, f.denominator]
    return out
