"""Mounted twice (parnian/urls.py): /library/ (books, namespace «library») and /lab/ (teaching aids, namespace «lab»)."""
from django.urls import path

from . import views


def patterns(kind):
    k = {"kind": kind}
    return [
        path("", views.home, k, name="home"),
        path("find/", views.catalog, k, name="catalog"),
        path("item/<int:pk>/", views.item, k, name="item"),
        path("item/<int:pk>/edit/", views.item_edit, k, name="edit"),
        path("add/", views.item_edit, k, name="add"),
        path("mine/", views.mine, k, name="mine"),
        path("desk/", views.desk, k, name="desk"),
        path("lend/", views.lend, k, name="lend"),
        path("donate/", views.donate, k, name="donate"),
        path("donations/", views.donations, k, name="donations"),
        path("categories/", views.categories, k, name="categories"),
        path("settings/", views.settings_view, k, name="settings"),
    ]
