from django.urls import path
from django.views.generic import TemplateView

from . import exports, setup_views, views

urlpatterns = [
    path("", views.home, name="home"),
    path("events/", views.event_list, name="event_list"),
    path("privacy/", TemplateView.as_view(template_name="pages/privacy.html"), name="privacy"),
    path("terms/", TemplateView.as_view(template_name="pages/terms.html"), name="terms"),
    path("e/<slug:slug>/", views.event_detail, name="event_detail"),
    path("manage/", views.manage, name="manage"),
    path("manage/<slug:slug>/report/", views.report, name="event_report"),
    path("manage/<slug:slug>/registration/", views.toggle_registration, name="event_toggle_registration"),
    path("manage/<slug:slug>/export/<slug:kind>/", exports.export, name="event_export"),
    # Making an event, and changing it
    path("events/new/", setup_views.new, name="event_new"),
    path("events/new/when/", setup_views.new_when, name="event_new_when"),
    path("manage/<slug:slug>/what/", setup_views.what, name="event_what"),
    path("manage/<slug:slug>/when/", setup_views.when, name="event_when"),
    path("manage/<slug:slug>/who/", setup_views.who, name="event_who"),
    path("manage/<slug:slug>/check/", setup_views.check, name="event_check"),
    path("manage/<slug:slug>/publish/", setup_views.publish, name="event_publish"),
    path("manage/<slug:slug>/ask/", setup_views.ask, name="event_ask"),
    path("manage/<slug:slug>/send-back/", setup_views.send_back, name="event_send_back"),
    path("manage/<slug:slug>/hide/", setup_views.hide, name="event_hide"),
    path("manage/<slug:slug>/cancel/", setup_views.cancel, name="event_cancel"),
    path("manage/<slug:slug>/delete/", setup_views.delete, name="event_delete"),
    path("manage/<slug:slug>/blocks/", setup_views.blocks, name="event_blocks"),
    path("manage/<slug:slug>/questions/", setup_views.questions, name="event_questions"),
    path("manage/<slug:slug>/questions/add/", setup_views.question, name="event_question_add"),
    path("manage/<slug:slug>/questions/<int:pk>/", setup_views.question, name="event_question"),
    path("manage/<slug:slug>/questions/<int:pk>/delete/", setup_views.question_delete, name="event_question_delete"),
    path("manage/<slug:slug>/report/details/", setup_views.report_details, name="event_report_details"),
    path("events/kinds/", setup_views.kinds, name="event_kinds"),
    path("events/kinds/add/", setup_views.kind, name="event_kind_add"),
    path("events/kinds/<slug:slug>/", setup_views.kind, name="event_kind"),
]
