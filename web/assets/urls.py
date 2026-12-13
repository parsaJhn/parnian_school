from django.urls import path

from . import views

app_name = "assets"
urlpatterns = [
    path("", views.index, name="index"),
    path("new/", views.asset_edit, name="new"),
    path("<int:pk>/", views.asset_edit, name="edit"),
    path("rooms/", views.rooms, name="rooms"),
    path("import/", views.import_view, name="import"),
]
