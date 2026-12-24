from django.urls import path
from django.views.generic import RedirectView

from . import room_views, views

urlpatterns = [
    path("e/<slug:slug>/who-came/", views.who_came, name="who_came"),
    path("e/<slug:slug>/who-came/print/", views.to_print, name="who_came_print"),
    path("e/<slug:slug>/who-came/<int:pk>/", views.who_came, name="who_came_on"),
    path("e/<slug:slug>/who-came/<int:pk>/names/<int:registration_id>/", views.tick, name="tick_name"),
    path("e/<slug:slug>/who-came/<int:pk>/teams/<int:team_id>/", views.tick_team, name="tick_team"),
    path("e/<slug:slug>/who-came/<int:pk>/later/", views.tick_later, name="tick_later"),
    path("e/<slug:slug>/who-came/<int:pk>/ids/", views.type_ids, name="who_came_ids"),
    path("e/<slug:slug>/who-came/<int:pk>/add/", views.add, name="who_came_add"),
    path("e/<slug:slug>/who-came/<int:pk>/print/", views.to_print, name="who_came_print"),
    path("manage/<slug:slug>/who-came/", views.lists, name="name_lists"),
    path("manage/<slug:slug>/who-came/all/", views.lists_for_all, name="name_lists_for_all"),
    path("manage/<slug:slug>/who-came/<int:pk>/rename/", views.list_rename, name="name_list_rename"),
    path("manage/<slug:slug>/who-came/<int:pk>/remove/", views.list_remove, name="name_list_remove"),
    # Room by room
    path("manage/<slug:slug>/hackathon/attendance/", room_views.classroom_lists, name="classroom_lists"),
    path("manage/<slug:slug>/hackathon/attendance/<int:pk>/", room_views.classroom_list, name="classroom_list"),
    path("manage/<slug:slug>/hackathon/attendance/requests/<int:pk>/", room_views.request_decide, name="classroom_request"),
    path("manage/<slug:slug>/hackathon/attendance/takers/", room_views.takers, name="attendance_takers"),
    path("attendance/<str:token>/", room_views.take, name="attendance_take"),
    # The pages that these took the place of.
    path("door/<slug:slug>/list/", RedirectView.as_view(pattern_name="who_came_print")),
    path("door/<slug:slug>/walk-in/", RedirectView.as_view(pattern_name="who_came")),
    path("manage/<slug:slug>/hackathon/attendance/sessions/<int:pk>/", RedirectView.as_view(pattern_name="classroom_list")),
    path("manage/<slug:slug>/hackathon/attendance/report/", RedirectView.as_view(pattern_name="event_export"), {"kind": "attendance"}),
]
