from urllib.parse import urlencode

from django.shortcuts import redirect
from django.urls import reverse


class PasswordChangeRequiredMiddleware:
    """Someone who came in with an emailed code or a temporary password chooses their own before any other page works."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and (user.must_change_password or request.session.get("came_by_code")):
            allowed = {reverse("password_change"), reverse("account_logout")}
            if request.path not in allowed and not request.path.startswith(("/static/", "/ops/healthz/")):
                url = reverse("password_change")
                if request.method == "GET":
                    url += "?" + urlencode({"next": request.get_full_path()})  # carry on there afterwards
                return redirect(url)
        return self.get_response(request)
