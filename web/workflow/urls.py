from django.urls import path

from . import views

app_name = "workflow"
urlpatterns = [
    path("", views.home, name="home"),
    path("new/", views.pick, name="pick"),
    path("new/<slug:code>/", views.fill, name="fill"),
    path("new/<slug:code>/<int:pk>/", views.fill, name="refill"),
    path("f/<int:pk>/", views.detail, name="detail"),
    path("f/<int:pk>/print/", views.print_view, name="print"),
    path("inbox/", views.inbox, name="inbox"),
    path("mine/", views.mine, name="mine"),
    path("about-me/", views.about_me, name="about_me"),
    path("archive/", views.archive, name="archive"),
    path("templates/", views.tpl_list, name="tpl_list"),
    path("templates/new/", views.tpl_edit, name="tpl_new"),
    path("templates/<int:pk>/", views.tpl_edit, name="tpl_edit"),
]
