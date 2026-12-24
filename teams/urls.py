from django.urls import path

from . import manage_views, problem_views, views

urlpatterns = [
    path("manage/<slug:slug>/teams/", manage_views.teams, name="event_teams"),
    path("manage/<slug:slug>/teams/new/", manage_views.team_new, name="event_team_new"),
    path("manage/<slug:slug>/teams/rules/", problem_views.rules, name="team_rules"),
    path("manage/<slug:slug>/teams/ticked/", manage_views.teams_ticked, name="event_teams_ticked"),
    path("manage/<slug:slug>/teams/<int:pk>/", manage_views.team, name="event_team"),
    path("manage/<slug:slug>/teams/<int:pk>/details/", manage_views.team_details, name="event_team_details"),
    path("manage/<slug:slug>/teams/<int:pk>/people/", manage_views.team_people, name="event_team_people"),
    path("manage/<slug:slug>/teams/<int:pk>/work/", manage_views.team_work, name="event_team_work"),
    path("manage/<slug:slug>/rooms/", manage_views.rooms, name="event_rooms"),
    path("manage/<slug:slug>/rooms/<int:pk>/", manage_views.room, name="event_room"),
    path("manage/<slug:slug>/rooms/<int:pk>/delete/", manage_views.room_delete, name="event_room_delete"),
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
