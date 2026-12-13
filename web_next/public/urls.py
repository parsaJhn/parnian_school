from django.urls import path

from . import views

app_name = "public"
urlpatterns = [
    path("", views.index, name="index"),
    path("contact/", views.contact, name="contact"),
    path("address/", views.address, name="address"),
    path("suggestion/", views.suggestion, name="suggestion"),
    path("register/", views.register_inquiry, name="register"),
]
