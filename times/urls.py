from django.urls import path

from . import views

urlpatterns = [
    path("manage/<slug:slug>/times/", views.times, name="event_times"),
    path("manage/<slug:slug>/times/give/", views.give, name="event_times_give"),
    path("manage/<slug:slug>/times/rest/", views.give_the_rest, name="event_times_rest"),
    path("manage/<slug:slug>/times/move/", views.move, name="event_times_move"),
    path("manage/<slug:slug>/times/place/", views.place, name="event_times_place"),
    path("manage/<slug:slug>/times/clear/", views.clear, name="event_times_clear"),
    path("manage/<slug:slug>/times/<int:team_id>/", views.team_time, name="event_team_time"),
    path("e/<slug:slug>/times/", views.order, name="event_order"),
]
