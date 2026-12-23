from django.utils.functional import SimpleLazyObject

from .selectors import Work


def work(request):
    """{{ work }}: which links the menus show. Looked up only when a page asks."""
    return {"work": SimpleLazyObject(lambda: Work(request.user))}
