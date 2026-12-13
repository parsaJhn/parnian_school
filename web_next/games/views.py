import json

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.jalali import JalaliDateField
from core.models import Grade
from core.permissions import has

from .models import Challenge, Game, Score


class ChallengeForm(forms.ModelForm):
    starts_on = JalaliDateField(label="شروع", year_from=1404)
    ends_on = JalaliDateField(label="پایان", year_from=1404)
    grades = forms.ModelMultipleChoiceField(Grade.objects.filter(level__kind="school"), label="پایه‌ها",
                                            required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = Challenge
        fields = ["game", "title", "grades", "starts_on", "ends_on", "prize", "winners_count"]


def _active_challenges(student=None):
    today = timezone.localdate()
    qs = Challenge.objects.filter(starts_on__lte=today, ends_on__gte=today).select_related("game")
    if student:
        qs = [c for c in qs if not c.grades.exists() or c.grades.filter(pk=student.grade_id).exists()]
    return qs


@login_required
def index(request):
    st = getattr(request.user, "student", None)
    manage = has(request.user, "games.manage")
    form = ChallengeForm(request.POST or None) if manage else None
    if form and request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        c.created_by = request.user
        c.save()
        form.save_m2m()
        messages.success(request, "چالش ساخته شد.")
        return redirect("games:index")
    challenges = _active_challenges(st)
    return render(request, "games/index.html", {"games": Game.objects.filter(is_active=True), "challenges": challenges,
                                                "form": form, "past": Challenge.objects.filter(
                                                    ends_on__lt=timezone.localdate())[:10] if manage else []})


@login_required
def play(request, slug):
    g = get_object_or_404(Game, slug=slug, is_active=True)
    st = getattr(request.user, "student", None)
    best = Score.objects.filter(game=g, student=st).aggregate(m=Max("score"))["m"] if st else None
    challenge = next((c for c in _active_challenges(st) if c.game_id == g.pk), None)
    return render(request, "games/play.html", {"g": g, "best": best, "challenge": challenge})


@login_required
@require_POST
def submit_score(request, slug):
    g = get_object_or_404(Game, slug=slug)
    st = getattr(request.user, "student", None)
    if not st:
        return JsonResponse({"ok": False, "msg": "فقط دانش‌آموزان امتیاز می‌گیرند."})
    try:
        score = int(json.loads(request.body).get("score", 0))
    except (ValueError, TypeError, json.JSONDecodeError):
        return JsonResponse({"ok": False}, status=400)
    score = max(0, min(score, 100000))
    challenge = next((c for c in _active_challenges(st) if c.game_id == g.pk), None)
    Score.objects.create(game=g, student=st, score=score, challenge=challenge)
    return JsonResponse({"ok": True})


@login_required
def leaderboard(request, pk):
    c = get_object_or_404(Challenge, pk=pk)
    best = {}
    for s in Score.objects.filter(challenge=c).select_related("student", "student__school_class"):
        if s.student_id not in best or s.score > best[s.student_id].score:
            best[s.student_id] = s
    rows = sorted(best.values(), key=lambda s: (-s.score, s.played_at))
    return render(request, "games/leaderboard.html", {"c": c, "rows": rows[:50]})
