from django.urls import path

from . import views

app_name = "docarchive"
urlpatterns = [
    path("", views.index, name="index"),
    path("new/", views.edit, name="new"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/edit/", views.edit, name="edit"),
    path("<int:pk>/delete/", views.delete, name="delete"),
    path("file/<int:pk>/", views.file_view, name="file"),
    path("file/<int:pk>/delete/", views.file_delete, name="file_delete"),
]
