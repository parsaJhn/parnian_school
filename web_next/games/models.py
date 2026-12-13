"""Educational HTML5 games and challenges.

A game is a self-contained HTML page under static/games/<slug>/index.html. It runs in a same-origin iframe and
reports its result with:  parent.postMessage({type: "parnian-score", score: 87}, location.origin)
The host page posts the score to the server; the challenge decides who wins a prize.
"""
from django.conf import settings
from django.db import models

from academics.models import Student
from core.models import Grade


class Game(models.Model):
    slug = models.SlugField(unique=True)
    title = models.CharField("نام بازی", max_length=100)
    subject = models.CharField("موضوع", max_length=40, blank=True)        # ریاضی، زبان، ...
    description = models.TextField("توضیح", blank=True)
    color = models.CharField(max_length=7, default="#ff9f0a")
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.title


class Challenge(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="challenges", verbose_name="بازی")
    title = models.CharField("عنوان چالش", max_length=120)
    grades = models.ManyToManyField(Grade, blank=True, verbose_name="پایه‌های شرکت‌کننده")
    starts_on = models.DateField("شروع")
    ends_on = models.DateField("پایان")
    prize = models.CharField("جایزه", max_length=160, blank=True)
    winners_count = models.PositiveSmallIntegerField("تعداد برندگان", default=3)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-starts_on"]


class Score(models.Model):
    challenge = models.ForeignKey(Challenge, null=True, blank=True, on_delete=models.CASCADE, related_name="scores")
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="scores")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="game_scores")
    score = models.PositiveIntegerField()
    played_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-score", "played_at"]
