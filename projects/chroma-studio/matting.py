"""Adaptive green-screen matting with a small, bundled neural edge estimator."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi


@dataclass(frozen=True)
class Settings:
    strength: float = 0.50
    edge: float = 0.50
    despill: float = 0.80
    enclosed: bool = False
    key: tuple | None = None


def ramp(x, lo, hi):
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def thumbnail(im, limit):
    size = np.array(im.size)
    size = tuple(np.maximum(1, np.rint(size * min(1, limit / max(size))).astype(int)))
    return im.resize(size, Image.Resampling.BILINEAR) if size != im.size else im


def select_key(im):
    a = np.asarray(thumbnail(im.convert("RGBA"), 256), np.float32) / 255
    r, g, b, opacity = a.transpose(2, 0, 1)
    green = (g > .065) & (g - np.maximum(r, b) > .085 * g + .025) & (opacity > .6)
    if np.count_nonzero(green) < max(4, int(g.size * .001)):
        return None
    # A garment in the middle should have less influence than the backdrop.
    h, w = green.shape
    y, x = np.ogrid[:h, :w]
    border = (y < .12*h) | (y >= .88*h) | (x < .12*w) | (x >= .88*w)
    ratios = a[:, :, [0, 2]][green] / g[green, None]
    weights = (1 + 4 * border[green]) * (.25 + g[green])
    bins = np.clip((ratios * 12).astype(int), 0, 11)
    hist = np.bincount(bins[:, 0] * 12 + bins[:, 1], weights, minlength=144)
    mode = np.array(np.unravel_index(np.argmax(ndi.gaussian_filter(hist.reshape(12,12), .8)), (12,12)))
    nearby = np.max(np.abs(bins - mode), axis=1) <= 2
    if not np.any(nearby):
        return None
    pixels = a[:, :, :3][green][nearby]
    return tuple(int(v) for v in np.rint(np.median(pixels, axis=0) * 255))


def purity(rgb, ref):
    g = rgb[..., 1]
    # Ratio to local brightness keeps folds and darker regions of the screen keyed.
    rr = (g - rgb[..., 0]) / np.maximum(g, .032)
    bb = (g - rgb[..., 2]) / np.maximum(g, .032)
    return np.minimum(rr / max(.10, 1 - ref[0]/max(ref[1], .02)),
                      bb / max(.10, 1 - ref[2]/max(ref[1], .02)))


def estimate_field(rgb, seeds, fallback, sigma):
    if not np.any(seeds):
        return np.broadcast_to(fallback, rgb.shape), np.full(seeds.shape, 1e4, np.float32)
    dist, index = ndi.distance_transform_edt(~seeds, return_indices=True)
    weights = ndi.gaussian_filter(seeds.astype(np.float32), sigma)
    divisor = np.maximum(weights[seeds], 1e-6)
    data = np.empty_like(rgb)
    for i in range(3):
        sums = ndi.gaussian_filter(rgb[..., i] * seeds, sigma)
        channel = np.zeros_like(weights)
        channel[seeds] = sums[seeds] / divisor
        data[..., i] = channel[tuple(index)]
    return data, dist.astype(np.float32)


def features(c, bg, fg):
    direction = fg - bg
    diff = c - bg
    norm = np.sum(direction * direction, axis=1)
    linear = np.clip(np.sum(diff * direction, axis=1) / np.maximum(norm, .002), 0, 1)
    residual = np.sqrt(np.sum((diff - linear[:, None] * direction)**2, axis=1))
    return np.column_stack((c, bg, fg, linear, residual, np.sqrt(norm))).astype(np.float32)


@lru_cache(maxsize=1)
def weights():
    path = Path(__file__).resolve().parent / 'model' / 'edge_matte.npz'
    with np.load(path, allow_pickle=False) as f:
        return [(f['w'+str(i)], f['b'+str(i)]) for i in range(3)]


def neural_alpha(c, bg, fg):
    x = features(c, bg, fg)
    for i, (w, b) in enumerate(weights()):
        x = x @ w + b
        if i != 2:
            np.maximum(x, 0, out=x)
    return np.clip(x[:, 0], 0, 1)


def image_field(data):
    return Image.fromarray(np.uint8(np.clip(data * 255 + .5, 0, 255)))


def matte(image, cfg=Settings(), fixed_key=None):
    image = image.convert('RGBA')
    key = cfg.key or fixed_key or select_key(image)
    if key is None:
        return image
    ref = np.array(key, np.float32) / 255
    proxy = thumbnail(image, 720)
    sample = np.asarray(proxy, np.float32) / 255
    rgb = sample[..., :3]
    valid = sample[..., 3] > .15
    sat = purity(rgb, ref)
    s = cfg.strength - .5
    sure_bg = (sat > .80 - .26*s) & valid & (rgb[..., 1] > .038)
    sure_fg = ((sat < .04 - .14*s) | (rgb.max(axis=-1) < .027)) & valid
    # Interior samples provide cleaner foreground colours than mixed boundary pixels.
    # Thin strands can share the screen hue: locally they dim the green plate.
    # Reconstruct its upper envelope and follow only details connected to a subject.
    g = sample[..., 1]
    plate_g = ndi.grey_closing(g, size=(7, 7))
    dim = plate_g - g > np.maximum(.012, .035 * plate_g)
    mixed = (sat < .80 - .26*s) | dim
    support = ndi.binary_propagation(sure_fg, mask=ndi.maximum_filter(mixed & valid, size=3))
    strands = dim & support & valid
    sure_bg &= ~strands
    fg_core = ndi.minimum_filter(sure_fg, size=3)
    fg_seeds = fg_core if np.any(fg_core) else sure_fg
    bg_core = ndi.minimum_filter(sure_bg, size=3)
    bg_field, db = estimate_field(rgb, bg_core if np.any(bg_core) else sure_bg, ref, 2.5)
    fg_field, df = estimate_field(rgb, fg_seeds, np.zeros(3, np.float32), 1.0)
    scale = image.width / proxy.width
    # Work on a narrow band in physical pixels, with a lower bound for the proxy grid.
    band = max(3.0, (9 + 10*cfg.edge) / scale)
    near_f = 1 - ramp(df, band*.48, band)
    near_b = 1 - ramp(db, band*.48, band)
    near = near_f * near_b
    # Keep long wisps outside the narrow band; background folds away from the
    # subject have no connected foreground support.
    fine = support & mixed & valid & (db < max(3, band))
    near = np.maximum(near, fine.astype(np.float32))
    if cfg.enclosed:
        reachable = sat > (.14 - .15*s)
        border = np.zeros_like(reachable)
        border[[0,-1], :] = reachable[[0,-1], :]
        border[:, [0,-1]] = reachable[:, [0,-1]]
        outside = ndi.binary_propagation(border, mask=reachable)
        # Keep enclosed islands, but do not create a hard seam on the outside edge.
        keep = reachable & ~ndi.maximum_filter(outside, size=3)
    else:
        keep = np.zeros_like(sure_fg)
    fields = [image_field(bg_field), image_field(fg_field),
              image_field(np.stack((near, keep, near_b), axis=-1)),
              image_field(np.stack((strands, plate_g, fine), axis=-1))]
    out = Image.new('RGBA', image.size)
    for top in range(0, image.height, 192):
        bottom = min(top+192, image.height)
        strip = (0, top, image.width, bottom)
        data = np.asarray(image.crop(strip), np.float32) / 255
        c = data[..., :3]
        # Resize the same global field into each strip so that strips meet exactly.
        box = (0, top*proxy.height/image.height, proxy.width, bottom*proxy.height/image.height)
        local = [np.asarray(f.resize((image.width, bottom-top), Image.Resampling.BILINEAR, box=box),
                            np.float32) / 255 for f in fields]
        bg, fg, masks, details = local
        p = purity(c, ref)
        a = 1 - ramp(p, .08 - .20*s, .76 - .44*s)
        a = np.where(np.max(c, axis=-1) < .012, 1, a)
        delta = np.max(np.abs(c - bg), axis=-1)
        process = (masks[..., 0] > .01) & (delta > .014) & (data[..., 3] > .001)
        if np.any(process):
            estimate = neural_alpha(c[process], bg[process], fg[process])
            blend = masks[..., 0][process]
            a[process] += blend * (estimate - a[process])
        # A green-tinted, darker filament may be mixed black hair. A direct
        # transmission estimate keeps it even when there is no opaque hair sample.
        back_g = np.maximum(bg[..., 1], details[..., 1])
        dark_alpha = np.clip(1 - c[..., 1] / np.maximum(back_g, .025), 0, 1)
        a = np.maximum(a, dark_alpha * details[..., 0] * ramp(p, .30, .78))
        a = np.where((p > .45) & (delta < .012) & (details[..., 0] < .35), 0, a)
        # Black/white clip also suppresses sensor noise around a solid matte.
        lo = .025 + .09 * cfg.strength
        hi = .965 - .04*(1-cfg.edge)
        a = np.clip((a - lo) / (hi-lo), 0, 1)
        a = np.maximum(a, masks[..., 1])
        if cfg.despill > 0:
            mix = (1-a)[..., None]
            recovery = (c-bg) * mix / np.maximum(a[..., None], .07)
            color = np.clip(c + cfg.despill * recovery, 0, 1)
            if np.any(process):
                m = a[process, None]
                edge_fg, edge_bg = fg[process], bg[process]
                residual = np.max(np.abs(c[process] - (m*edge_fg + (1-m)*edge_bg)), axis=1)
                confidence = (1-ramp(residual, .025, .13)) * masks[..., 0][process]
                w = (1-m) * confidence[:, None] * cfg.despill
                color[process] += w * (edge_fg - color[process])
            excess = np.maximum(0, color[..., 1] - np.maximum(color[..., 0], color[..., 2]))
            color[..., 1] -= cfg.despill * excess * masks[..., 2] * (1-masks[..., 1])
        else:
            color = c
        data[..., :3] = np.where(a[..., None] > 0, color, 0)
        data[..., 3] *= a
        out.paste(image_field(data), (0, top))
    return out
