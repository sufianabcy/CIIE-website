from django.urls import path

from . import views

urlpatterns = [
    path("status/", views.status, name="ops_status"),
    path("tick/", views.tick, name="ops_tick"),
    path("healthz/", views.healthz, name="healthz"),
]
