from django.urls import path, re_path, reverse_lazy
from django.views.generic import RedirectView

from . import views


def to(name):
    return RedirectView.as_view(pattern_name=name, query_string=True)


urlpatterns = [
    path("signin/", views.signin, name="signin"),
    path("signin/code/", views.CodeDoor.as_view(), name="signin_code"),
    path("me/profile/", views.profile, name="profile"),
    path("me/password/", views.password_change, name="password_change"),
    # The sign-in page takes the place of allauth's own pages, and of the old faculty one.
    path("signin/password/", to("signin")),
    path("accounts/login/", to("signin")),
    path("accounts/signup/", to("signin_code")),
    re_path(r"^accounts/password/", to("signin_code")),
    path("accounts/login/code/", RedirectView.as_view(url=reverse_lazy("signin_code", query={"old_code": 1}))),  # after a code that no longer works
]
