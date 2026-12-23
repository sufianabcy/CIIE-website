from django.urls import path

from . import views

urlpatterns = [
    path("e/<slug:slug>/my-team/", views.own_team, name="own_team"),
    path("e/<slug:slug>/my-team/start/", views.start_own_team, name="own_team_start"),
    path("e/<slug:slug>/my-team/add/", views.add_own_teammate, name="own_team_add"),
    path("e/<slug:slug>/my-team/change/", views.change_own_team, name="own_team_change"),
]
