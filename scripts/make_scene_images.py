"""Login-scene pictures: cut the light background away (flood fill from the edges, soft edge) and save small WebP files."""
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

SRC = Path(sys.argv[1])
OUT = Path(__file__).resolve().parents[1] / "web" / "static" / "img" / "scene"
NAMES = {"74.webp": "book", "75.png": "microscope", "76.webp": "cube", "77.webp": "atom", "78.png": "geometry",
         "79.webp": "backpack", "80.png": "palette", "81.png": "robot"}
SIZE = 260


def keep_main(mask):
    """drop detached pieces (floor shadows, loose bubbles): keep parts at least 6% the size of the biggest one"""
    import numpy as np
    from collections import deque
    a = np.array(mask) > 0
    h, w = a.shape
    lab = np.zeros((h, w), dtype=np.int32)
    sizes, n = {}, 0
    for y in range(h):
        for x in range(w):
            if a[y, x] and not lab[y, x]:
                n += 1
                q, cnt = deque([(y, x)]), 0
                lab[y, x] = n
                while q:
                    cy, cx = q.popleft()
                    cnt += 1
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < h and 0 <= nx < w and a[ny, nx] and not lab[ny, nx]:
                            lab[ny, nx] = n
                            q.append((ny, nx))
                sizes[n] = cnt
    if not sizes:
        return mask
    big = max(sizes.values())
    keep = [k for k, v in sizes.items() if v >= 0.06 * big]
    return Image.fromarray((np.isin(lab, keep) * 255).astype("uint8"))


HOLES = {"atom", "geometry", "palette", "cube", "microscope", "book"}   # enclosed background to clear
CROP_BOTTOM = {"robot": 0.10}                                          # floor stripe under the feet


def clear_holes(im, mask, bg):
    """background-coloured areas enclosed by the object (e.g. between the atom's rings) → transparent"""
    import numpy as np
    from collections import deque
    a = np.asarray(im).astype(int)
    d = np.abs(a - np.array(bg)).sum(axis=2)
    near = (d < 30) & (np.array(mask) > 0)
    h, w = near.shape
    seen = np.zeros_like(near)
    out = np.array(mask).copy()
    for y in range(h):
        for x in range(w):
            if near[y, x] and not seen[y, x]:
                q, pts = deque([(y, x)]), []
                seen[y, x] = True
                while q:
                    cy, cx = q.popleft()
                    pts.append((cy, cx))
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < h and 0 <= nx < w and near[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            q.append((ny, nx))
                if len(pts) > 40:
                    for cy, cx in pts:
                        out[cy, cx] = 0
    return Image.fromarray(out)


def cut(path, name=""):
    im = Image.open(path).convert("RGB")
    im.thumbnail((640, 640))
    w, h = im.size
    marker = (255, 0, 255)
    work = im.copy()
    for xy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]:
        if work.getpixel(xy) != marker:
            ImageDraw.floodfill(work, xy, marker, thresh=34)
    diff = ImageChops.difference(work, Image.new("RGB", (w, h), marker)).convert("L")
    hard = diff.point(lambda v: 0 if v < 8 else 255)
    hard = keep_main(hard)
    if name in HOLES:
        hard = clear_holes(im, hard, im.getpixel((2, 2)))
    if name in CROP_BOTTOM:
        box0 = hard.getbbox()
        if box0:
            cut_y = int(box0[3] - (box0[3] - box0[1]) * CROP_BOTTOM[name])
            ImageDraw.Draw(hard).rectangle([0, cut_y, w, h], fill=0)
    alpha = hard.filter(ImageFilter.GaussianBlur(1.6))
    out = im.convert("RGBA")
    out.putalpha(alpha)
    box = out.getbbox()
    if box:
        out = out.crop(box)
    out.thumbnail((SIZE, SIZE), Image.LANCZOS)
    return out


OUT.mkdir(parents=True, exist_ok=True)
for src, name in NAMES.items():
    p = SRC / src
    img = cut(p, name)
    dst = OUT / f"{name}.webp"
    img.save(dst, "WEBP", quality=82, method=6)
    print(f"{name}: {img.size} {dst.stat().st_size // 1024} KB")
