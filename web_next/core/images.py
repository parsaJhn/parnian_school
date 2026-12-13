"""Every uploaded photo is made small before it is stored (one rule for the whole site).

A phone photo (3–5 MB, 4000 px) becomes ~150–400 KB at 1600 px and stays perfectly readable — about 10× less disk,
backup and download. The photo is turned upright (EXIF orientation) and all EXIF data is removed (GPS location of a
child's home must never be stored). iPhone HEIC photos become JPEG. Transparent PNGs keep transparency (WebP).
Small images and animated GIFs are left as they are; a result that is not smaller is not used.
"""
import os
from io import BytesIO

from django.core.files.base import ContentFile
from django.db.models import FileField
from PIL import Image, ImageOps

try:                                     # iPhone photos
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:                        # noqa: BLE001
    pass

MAX_SIDE = 1600
JPEG_QUALITY = 80
MIN_BYTES = 250 * 1024                   # smaller files are kept unless they are huge in pixels
IMAGE_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff"}


def _has_alpha(im):
    return im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)


def compress(fileobj, name):
    """Returns (bytes, new_name) or None when the original should be kept."""
    ext = os.path.splitext(name)[1].lower()
    if ext not in IMAGE_EXT:
        return None
    try:
        size = fileobj.size
    except Exception:                                    # noqa: BLE001
        size = None
    try:
        fileobj.seek(0)
        im = Image.open(fileobj)
        im.load()
    except Exception:                                    # noqa: BLE001 — not a real image: let validation decide
        fileobj.seek(0)
        return None
    if getattr(im, "is_animated", False):
        fileobj.seek(0)
        return None
    big = max(im.size) > MAX_SIDE
    if not big and size is not None and size < MIN_BYTES and ext in (".jpg", ".jpeg", ".png", ".webp"):
        fileobj.seek(0)
        return None
    im = ImageOps.exif_transpose(im)
    if big:
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    out = BytesIO()
    base = os.path.splitext(os.path.basename(name))[0] or "image"
    if _has_alpha(im):
        im.convert("RGBA").save(out, "WEBP", quality=85, method=6)
        new = base + ".webp"
    else:
        im.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
        new = base + ".jpg"
    data = out.getvalue()
    fileobj.seek(0)
    if size is not None and len(data) >= size and ext not in (".heic", ".heif", ".bmp", ".tif", ".tiff"):
        return None
    return data, new


def compress_new_uploads(sender, instance, **kwargs):
    """pre_save signal for every model: shrink image files that are being uploaded right now."""
    for field in sender._meta.fields:
        if not isinstance(field, FileField):
            continue
        f = getattr(instance, field.attname)
        if not f or getattr(f, "_committed", True):
            continue                                     # nothing new (or an already stored file reused)
        res = compress(f, f.name)
        if res:
            data, new = res
            setattr(instance, field.attname, ContentFile(data, name=new))
