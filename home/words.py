"""Days and times in words, for the pages that show what is on now and what comes next."""

from datetime import timedelta

from django.utils import timezone
from django.utils.formats import date_format

SOON = timedelta(hours=2)


def is_on(event) -> bool:
    """It is going on, or about to start."""
    return not event.is_over and event.starts_at <= timezone.now() + SOON


def moment(at) -> str:
    """"today, 5:30 PM", or with the date when it is another day."""
    local, today = timezone.localtime(at), timezone.localdate()
    day = {today: "today", today + timedelta(days=1): "tomorrow"}.get(local.date()) or date_format(local, "D j M")
    return f"{day}, {date_format(local, 'g:i A')}"
