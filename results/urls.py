from django.urls import path

from . import views

urlpatterns = [
    path("manage/<slug:slug>/winners/", views.winners, name="event_winners"),
    path("manage/<slug:slug>/winners/choose/", views.choose, name="event_winners_choose"),
    path("manage/<slug:slug>/winners/show/", views.show, name="event_winners_show"),
    path("manage/<slug:slug>/winners/hide/", views.hide, name="event_winners_hide"),
]
