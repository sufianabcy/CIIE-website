from django.urls import path

from . import manage_views, views

urlpatterns = [
    path("manage/<slug:slug>/rounds/", manage_views.rounds, name="event_rounds"),
    path("manage/<slug:slug>/rounds/add/", manage_views.round_page, name="event_round_add"),
    path("manage/<slug:slug>/rounds/<int:pk>/", manage_views.round_page, name="event_round"),
    path("manage/<slug:slug>/rounds/<int:pk>/delete/", manage_views.round_delete, name="event_round_delete"),
    path("manage/<slug:slug>/rounds/<int:pk>/who-goes-on/", manage_views.who_goes_on, name="event_who_goes_on"),
    path("manage/<slug:slug>/rounds/<int:pk>/<slug:action>/", manage_views.round_do, name="event_round_do"),
    path("manage/<slug:slug>/mark-sheets/", manage_views.mark_sheets, name="event_mark_sheets"),
    path("manage/<slug:slug>/judges/", manage_views.judges, name="event_judges"),
    path("manage/<slug:slug>/judges/clear/", manage_views.judges_clear, name="event_judges_clear"),
    path("manage/<slug:slug>/judges/<int:pk>/", manage_views.judge, name="event_judge"),
    path("manage/<slug:slug>/judges/sheets/<int:pk>/delete/", manage_views.sheet_delete, name="event_judge_sheet_delete"),
    path("manage/<slug:slug>/marks/", manage_views.marks, name="event_marks"),
    path("manage/<slug:slug>/marks/<int:pk>/", manage_views.change_marks, name="event_marks_change"),
    path("faculty/<slug:slug>/", views.your_teams, name="judge_teams"),
    path("faculty/marks/<int:pk>/", views.mark_sheet, name="judge_sheet"),
]
