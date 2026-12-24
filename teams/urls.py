from django.urls import path

from . import problem_views, views

urlpatterns = [
    path("manage/<slug:slug>/teams/rules/", problem_views.rules, name="team_rules"),
    path("manage/<slug:slug>/problems/", problem_views.problems, name="event_problems"),
    path("manage/<slug:slug>/problems/add/", problem_views.problem, name="event_problem_add"),
    path("manage/<slug:slug>/problems/several/", problem_views.problems_add, name="event_problems_add"),
    path("manage/<slug:slug>/problems/<int:pk>/", problem_views.problem, name="event_problem"),
    path("manage/<slug:slug>/problems/<int:pk>/delete/", problem_views.problem_delete, name="event_problem_delete"),
    path("manage/<slug:slug>/ideas/", problem_views.event_ideas, name="event_ideas"),
    path("e/<slug:slug>/my-team/", views.own_team, name="own_team"),
    path("e/<slug:slug>/my-team/start/", views.start_own_team, name="own_team_start"),
    path("e/<slug:slug>/my-team/add/", views.add_own_teammate, name="own_team_add"),
    path("e/<slug:slug>/my-team/change/", views.change_own_team, name="own_team_change"),
    path("e/<slug:slug>/my-team/problem/", views.own_problem, name="own_problem"),
    path("e/<slug:slug>/my-team/idea/", views.own_idea, name="own_idea"),
]
