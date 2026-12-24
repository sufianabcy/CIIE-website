from django.urls import path
from django.views.generic import RedirectView

from . import exports, views

urlpatterns = [
    path("me/", views.my_events, name="my_events"),
    path("manage/<slug:slug>/", views.event_home, name="event_home"),
    path("manage/<slug:slug>/export/<slug:kind>/", exports.export, name="event_export"),
    # The addresses of the pages that became this one: some people have them in an email or a bookmark.
    path("me/events/", RedirectView.as_view(pattern_name="my_events")),
    path("faculty/", RedirectView.as_view(pattern_name="my_events")),
]
