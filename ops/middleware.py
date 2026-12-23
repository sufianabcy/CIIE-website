from django.http import HttpResponse


class WholePageMiddleware:
    """When a page asks for a part of itself (htmx) and the answer is to go somewhere else first, to sign in again for
    example, the whole page loads again and goes there. Else that other page would show up inside this one."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.headers.get("HX-Request") and response.status_code in (301, 302, 303):
            return HttpResponse(status=204, headers={"HX-Refresh": "true"})
        return response


class HealthCheckMiddleware:
    """Answer /ops/healthz/ before host checks and HTTPS redirects, for the host's health probe."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/ops/healthz/":
            return HttpResponse("ok", content_type="text/plain")
        return self.get_response(request)
