"""Login art: the Parnian robot (its checkerboard background is painted into the picture → removed: neutral grey/white
pixels connected to the border) and the pink 3D logo card, as small WebP files."""
import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

SRC = Path(sys.argv[1])
OUT = Path(__file__).resolve().parents[1] / "web" / "static" / "img" / "login"
OUT.mkdir(parents=True, exist_ok=True)

# ---- robot (blue background → chroma key with soft edges, blue fringe removed)
im = Image.open(SRC / "85.png").convert("RGB")
a = np.asarray(im).astype(float)
bgc = a[5:40, 5:40].reshape(-1, 3).mean(axis=0)            # the blue of the corner
d = np.sqrt(((a - bgc) ** 2).sum(axis=2))
alpha = np.clip((d - 60) / 90, 0, 1)                         # ≤60 from the blue → transparent, ≥150 → solid
blue_excess = np.clip(a[..., 2] - np.maximum(a[..., 0], a[..., 1]), 0, None)
a[..., 2] -= blue_excess * (1 - alpha) * 0.9                 # despill: no blue halo on the pink edges
rgba = np.dstack([np.clip(a, 0, 255), alpha * 255]).astype("uint8")
rob = Image.fromarray(rgba, "RGBA")
rob = rob.crop(rob.getbbox())
rob.thumbnail((420, 420), Image.LANCZOS)
rob.save(OUT / "robot.webp", "WEBP", quality=86, method=6)

# ---- logo: cut out of its pink background (flood fill from the edges, soft edge) → transparent logo
from PIL import ImageDraw
logo = Image.open(SRC / "84.webp").convert("RGB")
w, h = logo.size
work = logo.copy()
for xy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]:
    if work.getpixel(xy) != (0, 255, 0):
        ImageDraw.floodfill(work, xy, (0, 255, 0), thresh=26)
arr = np.asarray(work)
mask = ~((arr[..., 0] == 0) & (arr[..., 1] == 255) & (arr[..., 2] == 0))
# drop specks (tiny islands left by the background gradient); letters' dots are much bigger
lab = np.zeros(mask.shape, dtype=np.int32)
nlab, sizes = 0, {}
H, W = mask.shape
for yy in range(H):
    for xx in range(W):
        if mask[yy, xx] and not lab[yy, xx]:
            nlab += 1
            stack, cnt = [(yy, xx)], 0
            lab[yy, xx] = nlab
            while stack:
                cy, cx = stack.pop()
                cnt += 1
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < H and 0 <= nx < W and mask[ny, nx] and not lab[ny, nx]:
                        lab[ny, nx] = nlab
                        stack.append((ny, nx))
            sizes[nlab] = cnt
big_ids = [k for k, v in sizes.items() if v >= 400]
ys, xs = np.nonzero(np.isin(lab, big_ids))
y0, y1, x0, x1 = ys.min() - 14, ys.max() + 14, xs.min() - 14, xs.max() + 14     # the logo's own area
keep = []
for k in sizes:
    ky, kx = np.nonzero(lab == k)
    if y0 <= ky.mean() <= y1 and x0 <= kx.mean() <= x1:                            # dots inside stay, specks outside go
        keep.append(k)
mask = np.isin(lab, keep)
alpha = Image.fromarray((mask * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(1.0))
lg = logo.convert("RGBA")
lg.putalpha(alpha)
lg = lg.crop(lg.getbbox())
big = lg.copy()
big.thumbnail((520, 520), Image.LANCZOS)
big.save(OUT / "logo.webp", "WEBP", quality=88, method=6)
head = lg.copy()
head.thumbnail((400, 96), Image.LANCZOS)                       # header logo (2× for sharp screens)
STATIC_IMG = OUT.parent
head.save(STATIC_IMG / "logo-header.png", optimize=True)
icon = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
sq = lg.crop((0, 0, int(lg.width * 1.0), int(lg.height * 0.62)))   # the Persian word for the favicon
sq.thumbnail((240, 240), Image.LANCZOS)
icon.paste(sq, ((256 - sq.width) // 2, (256 - sq.height) // 2), sq)
icon.save(STATIC_IMG / "favicon-parnian.png", optimize=True)

for f in OUT.glob("*.webp"):
    print(f.name, Image.open(f).size, f.stat().st_size // 1024, "KB")
