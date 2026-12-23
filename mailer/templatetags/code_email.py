from django import template

from mailer.services import code_wait

register = template.Library()


@register.simple_tag(takes_context=True)
def code_still_waiting(context):
    """{% code_still_waiting as waiting %}: how long this visitor's code will still take, or nothing once it is sent."""
    return code_wait(context["request"].session.get("code_email"))
