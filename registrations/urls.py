from django.urls import path

from . import manage_views, views

urlpatterns = [
    path("e/<slug:slug>/register/", views.register_view, name="register"),
    path("e/<slug:slug>/answers/", views.answers_view, name="my_answers"),
    path("pass/<str:code>/", views.pass_view, name="pass"),
    path("pass/<str:code>/cancel/", views.cancel_view, name="cancel_registration"),
    path("manage/<slug:slug>/participants/", manage_views.participants, name="participants"),
    path("manage/<slug:slug>/participants/add/", manage_views.participant_add, name="participant_add"),
    path("manage/<slug:slug>/participants/new/", manage_views.participant_new, name="participant_new"),
    path("manage/<slug:slug>/participants/ticked/", manage_views.participants_ticked, name="participants_ticked"),
    path("manage/<slug:slug>/participants/<int:pk>/", manage_views.participant, name="participant"),
    path("manage/<slug:slug>/participants/<int:pk>/details/", manage_views.participant_details, name="participant_details"),
    path("manage/<slug:slug>/answers/", manage_views.event_answers, name="event_answers"),
]
