from django.urls import path

from . import views

app_name = "games"
urlpatterns = [
    path("", views.index, name="index"),
    path("play/<slug:slug>/", views.play, name="play"),
    path("play/<slug:slug>/score/", views.submit_score, name="submit_score"),
    path("challenge/<int:pk>/", views.leaderboard, name="leaderboard"),
]
