from django.urls import path, re_path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("events/starters/", views.starters, name="event_starters"),
    path("manage/<slug:slug>/people/", views.people, name="event_people"),
    path("manage/<slug:slug>/people/add/", views.add, name="event_people_add"),
    path("manage/<slug:slug>/people/give/", views.give, name="event_give_job"),
    path("manage/<slug:slug>/people/<int:pk>/", views.job, name="event_job"),
    path("manage/<slug:slug>/people/<int:pk>/remove/", views.remove, name="event_job_remove"),
    path("door/<slug:slug>/join/<str:token>/", views.volunteer_join, name="volunteer_join"),
    # The pages this one took the place of.
    re_path(r"^manage/(?P<slug>[-\w]+)/hackathon/(?:helpers|supervisors|volunteers)/(?:add/|\d+/)?$",
            RedirectView.as_view(pattern_name="event_people")),
]
