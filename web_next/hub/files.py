"""Attachments for tasks, messages and circulars (same files shared by every copy of a group item)."""
import os

from .models import ALLOWED_EXT, MAX_FILE, Attachment


def save_files(request, targets, field, max_files=10):
    """Saves request.FILES['files'] once and links a copy-record to every target. Returns an error text or ''."""
    files = request.FILES.getlist("files")[:max_files]
    bad = []
    stored = None
    for f in files:
        ext = os.path.splitext(f.name)[1].lower()
        if f.size > MAX_FILE:
            bad.append(f"«{f.name}» بزرگ‌تر از ۲۰ مگابایت است")
            continue
        if ext not in ALLOWED_EXT:
            if is_image(f):                                # .jfif / no extension / odd name: a real photo is fine
                f.name = os.path.splitext(f.name)[0] + ".jpg"
            else:
                bad.append(f"نوع فایل «{f.name}» پشتیبانی نمی‌شود")
                continue
        first = None
        for obj in targets:
            if first is None:
                first = Attachment.objects.create(**{field: obj}, file=f, name=f.name[:200], size=f.size)
                if first.file.size != first.size:                 # the photo was compressed on save
                    first.size = first.file.size
                    Attachment.objects.filter(pk=first.pk).update(size=first.size)
            else:
                Attachment.objects.create(**{field: obj}, file=first.file.name, name=first.name, size=first.size)
    return "؛ ".join(bad)


def is_image(f):
    """True when the upload really is a picture (checked by content, not by its name)."""
    from PIL import Image
    try:
        f.seek(0)
        Image.open(f).verify()
        return True
    except Exception:                                    # noqa: BLE001
        return False
    finally:
        f.seek(0)
