from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from .navigation import with_next


def profile_required(view):
    """Signed in, with their details given; otherwise they give them now, once, and come back."""

    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.profile_complete:
            return redirect(with_next("profile", request.get_full_path()))
        return view(request, *args, **kwargs)

    return wrapper
