from django.urls import path

from . import views

urlpatterns = [
    path("e/<slug:slug>/register/", views.register_view, name="register"),
    path("e/<slug:slug>/answers/", views.answers_view, name="my_answers"),
    path("pass/<str:code>/", views.pass_view, name="pass"),
    path("pass/<str:code>/cancel/", views.cancel_view, name="cancel_registration"),
]
