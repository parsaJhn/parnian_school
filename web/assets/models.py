"""«اموال و تجهیزات»: every room of every unit (class, office, computer site, warehouse…) with its equipment —
asset number (شماره‌ی اموال), item, count, condition and notes. Moves between rooms and every edit are kept."""
from django.conf import settings
from django.db import models

ROOM_KINDS = [("class", "کلاس"), ("office", "اداری"), ("site", "سایت رایانه"), ("lab", "آزمایشگاه"), ("store", "انبار"),
              ("other", "سایر")]
CONDITIONS = [("good", "سالم"), ("broken", "ناسالم"), ("repair", "در تعمیر"), ("gone", "اسقاط / خارج‌شده")]


class Room(models.Model):
    branch = models.ForeignKey("core.Branch", on_delete=models.PROTECT, related_name="rooms", verbose_name="شعبه")
    name = models.CharField("نام اتاق", max_length=80)
    kind = models.CharField("نوع", max_length=8, choices=ROOM_KINDS, default="class")
    sort_order = models.PositiveSmallIntegerField(default=50)

    class Meta:
        ordering = ["branch", "sort_order", "name"]
        unique_together = [("branch", "name")]

    def __str__(self):
        return f"{self.name} · {self.branch}"


class Asset(models.Model):
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="assets", verbose_name="محل")
    tag = models.CharField("شماره‌ی اموال", max_length=40, blank=True, db_index=True)
    name = models.CharField("وسیله", max_length=160)
    qty = models.PositiveIntegerField("تعداد", default=1)
    condition = models.CharField("وضعیت", max_length=8, choices=CONDITIONS, default="good")
    note = models.CharField("توضیحات", max_length=300, blank=True)
    needs_review = models.BooleanField("نیاز به بازبینی", default=False)
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["room", "tag", "name"]

    def __str__(self):
        return f"{self.tag} {self.name}".strip()


class AssetLog(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="logs")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    text = models.CharField(max_length=300)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
