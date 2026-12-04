import bisect
import math

import numpy as np
from rapidfuzz import process
from rapidfuzz.distance import OSA

KEYS = {c: (x + i, y) for y, (row, x) in enumerate((("qwertyuiop", 0.5), ("asdfghjkl", 1), ("zxcvbnm", 2))) for i, c in enumerate(row)}
LETTERS = sorted(KEYS)
SHAPE_STD, LOCATION_STD, LENGTH_PRUNE, NEAR, SAMPLES, FREQUENCY = 22.08 / 200, 0.5109, 8.42, 3, 32, 0.15
LOOP = ((1, 1), (1, -1), (-1, -1), (-1, 1))


def resample(paths, n):
    seg = np.linalg.norm(np.diff(paths, axis=1), axis=2)
    cum = np.concatenate([np.zeros((len(paths), 1), np.float32), np.cumsum(seg, axis=1)], axis=1)
    t = np.linspace(0, 1, n, dtype=np.float32)[None, :] * cum[:, -1:]
    i = np.clip((cum[:, None, :] <= t[:, :, None]).sum(2) - 1, 0, paths.shape[1] - 2)
    rows = np.arange(len(paths))[:, None]
    c0, c1 = cum[rows, i], cum[rows, i + 1]
    f = np.where(c1 > c0, (t - c0) / np.maximum(c1 - c0, 1e-9), 0)[..., None]
    return (paths[rows, i] * (1 - f) + paths[rows, i + 1] * f).astype(np.float32), cum[:, -1]


def normalise(g):
    lo, hi = g.min(1, keepdims=True), g.max(1, keepdims=True)
    return (g - (lo + hi) / 2) / np.maximum((hi - lo).max(2, keepdims=True), 1e-5)


class Glide:
    def __init__(self, words, width, height):
        kw, kh = width / 10, height / 4
        codes = np.full(256, -1, np.int16)
        codes[[ord(c) for c in LETTERS]] = range(26)
        keys = [(lambda a: a[a >= 0])(codes[np.frombuffer(w.lower().encode(), np.uint8)]).tolist() for w in words]
        words, keys = zip(*((w, k) for w, k in zip(words, keys) if k))
        self.words, self.size, self.r, self.step = words, (width, height), min(kw, kh), kw / 4
        self.centres = np.array([(KEYS[c][0] * kw, (KEYS[c][1] + 0.5) * kh) for c in LETTERS], np.float32)
        points = np.concatenate([self.centres, (self.centres[:, None] + np.array(LOOP, np.float32) * (kw / 4, kh / 4)).reshape(-1, 2)])
        doubled = [i for i, k in enumerate(keys) if any(a == b for a, b in zip(k, k[1:]))]
        loops = [[p for j, c in enumerate(keys[i]) for p in (range(26 + 4 * c, 30 + 4 * c) if j and c == keys[i][j - 1] else [c])] for i in doubled]
        self.owner = np.concatenate([np.arange(len(words)), doubled]).astype(np.int32)
        rows = [*keys, *loops]
        index = np.empty((len(rows), max(map(len, rows))), np.int16)
        for i, k in enumerate(rows):
            index[i, :len(k)], index[i, len(k):] = k, k[-1]
        parts = [resample(points[index[s:s + 1000]], SAMPLES) for s in range(0, len(rows), 1000)]
        self.templates, self.lengths = np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts])
        self.normal = normalise(self.templates)
        self.freq = -FREQUENCY * np.log(self.owner + 1.0)
        pair = np.array([k[0] * 26 + k[-1] for k in keys])[self.owner]
        order = np.argsort(pair, kind="stable")
        self.buckets = np.split(order, np.searchsorted(pair[order], range(1, 676)))

    def guess(self, width, height, points):
        user = np.array(points, np.float32) * (self.size[0] / width, self.size[1] / height)
        kept = [user[0]]
        for p in user[1:]:
            if np.hypot(*(p - kept[-1])) > self.step:
                kept.append(p)
        if len(kept) < 2:
            return []
        near = lambda p: np.argsort(np.linalg.norm(self.centres - p, axis=1))[:NEAR]
        ids = np.concatenate([self.buckets[a * 26 + b] for a in near(kept[0]) for b in near(kept[-1])])
        u, length = resample(np.array(kept)[None], SAMPLES)
        ids = ids[np.abs(self.lengths[ids] - length[0]) < LENGTH_PRUNE * self.r]
        t = self.templates[ids]
        shape = np.linalg.norm(self.normal[ids] - normalise(u), axis=2).mean(1)
        location = np.abs(t - u).sum(2).mean(1) / 2
        score = self.freq[ids] - 0.5 * (shape / SHAPE_STD) ** 2 - 0.5 * (location / (LOCATION_STD * self.r)) ** 2
        best = self.owner[ids[np.argsort(-score)]]
        return [self.words[i] for i in best[np.sort(np.unique(best, return_index=True)[1])[:3]]]


VOWELS = set("aeiou")
CONTRACTED = ("that", "there", "what", "he", "she", "who", "here", "where")


class Words:
    def __init__(self, words, learned=()):
        self.rank = {}
        for i, w in enumerate(words):
            self.rank.setdefault(w.lower(), (i, w.replace("'", "\u2019")))
        self.contra = {k.replace("'", ""): w for k, (r, w) in self.rank.items() if "'" in k and (k.replace("'", "") not in self.rank or self.rank[k.replace("'", "")][0] > 10 * r)}
        self.contra.update({w + "s": w + "\u2019s" for w in CONTRACTED}, i="I")
        self.pools = {}
        for w in learned:
            self.learn(w)
        self.index()

    def index(self):
        self.pools = {}
        for k in sorted(self.rank, key=lambda k: self.rank[k][0]):
            self.pools.setdefault(len(k), []).append(k)
        self.sorted = sorted(self.rank)
        self.ranks = np.array([self.rank[k][0] for k in self.sorted])

    def learn(self, word):
        k = word.lower().replace("\u2019", "'")
        if k not in self.rank:
            self.rank[k] = (3000, word)
            if self.pools:
                self.pools.setdefault(len(k), []).append(k)
                i = bisect.bisect(self.sorted, k)
                self.sorted.insert(i, k)
                self.ranks = np.insert(self.ranks, i, 3000)

    def known(self, word):
        return word.lower().replace("\u2019", "'") in self.rank

    def completions(self, prefix, n=2):
        p = prefix.lower()
        lo, hi = bisect.bisect_left(self.sorted, p), bisect.bisect_left(self.sorted, p + "\uffff")
        lo += lo < hi and self.sorted[lo] == p
        r = self.ranks[lo:hi]
        ids = np.argpartition(r, n)[:n] if len(r) > n else range(len(r))
        return [self.rank[self.sorted[lo + i]][1] for i in sorted(ids, key=lambda i: r[i])]

    def correct(self, typed, points=(), size=(1, 1)):
        t = typed.lower().replace("\u2019", "'")
        if t in self.contra:
            return self.contra[t]
        if t in self.rank:
            w = self.rank[t][1]
            return w if w != t and typed == t and len(t) > 2 and w[1:] == t[1:] else None
        if len(t) < 3 or not t.isalpha():
            return None
        pool = [w for n in range(len(t) - 2, len(t) + 3) for w in self.pools.get(n, ())]
        hits = process.extract(t, pool, scorer=OSA.distance, score_cutoff=2, limit=None)
        hits = sorted((self.rank[c][0], c) for c, _, _ in hits if self.rank[c][0] < 20000)[:40]
        kw, kh = size[0] / 10, size[1] / 4
        touches = [(x / kw, y / kh - 0.5) for x, y in points] if len(points) == len(t) else [KEYS.get(c, (0, 0)) for c in t]
        best = max(((-0.5 * math.log(1 + r) - cost(t, c, touches), c) for r, c in hits), default=None)
        if best and cost(t, best[1], touches) <= 4.0 and best[0] >= -7.5:
            return self.rank[best[1]][1]
        return None


def cost(t, c, touches):
    short = len(t) <= 5
    drop, add = (4.5, 4.5) if short else (3.0, 3.5)

    def sub(i, b):
        a = t[i]
        if a not in KEYS or b not in KEYS:
            return 5.0
        p, k, q = touches[i], KEYS[b], KEYS[a]
        d = max(2 * ((p[0] - k[0]) ** 2 + (p[1] - k[1]) ** 2 - (p[0] - q[0]) ** 2 - (p[1] - q[1]) ** 2) + 1.5, 1.0)
        return min(d, 2.5) if a in VOWELS and b in VOWELS and not short else d

    d = [[0.0] * (len(c) + 1) for _ in range(len(t) + 1)]
    for i in range(1, len(t) + 1):
        d[i][0] = d[i - 1][0] + (2.0 if i > 1 and t[i - 1] == t[i - 2] else drop)
    for j in range(1, len(c) + 1):
        d[0][j] = d[0][j - 1] + add
    for i in range(1, len(t) + 1):
        for j in range(1, len(c) + 1):
            v = min(d[i - 1][j] + (2.0 if i > 1 and t[i - 1] == t[i - 2] else drop), d[i][j - 1] + (2.0 if j > 1 and c[j - 1] == c[j - 2] else add),
                    d[i - 1][j - 1] + (0 if t[i - 1] == c[j - 1] else sub(i - 1, c[j - 1])))
            if i > 1 and j > 1 and t[i - 1] == c[j - 2] and t[i - 2] == c[j - 1]:
                v = min(v, d[i - 2][j - 2] + 2.5)
            d[i][j] = v
    return d[-1][-1] + (1.5 if t[0] != c[0] else 0)
