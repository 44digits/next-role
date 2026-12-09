from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

TIME_ZONE_COOKIE = "tz"


class BrowserTimeZoneMiddleware:
    """Show and read times in the browser's time zone.

    app.js stores the browser's IANA time zone (e.g. "America/New_York") in a
    cookie. Without a valid cookie, settings.TIME_ZONE is used.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        zone = _zone_from_name(request.COOKIES.get(TIME_ZONE_COOKIE, ""))
        if zone:
            timezone.activate(zone)
        else:
            timezone.deactivate()
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()


def _zone_from_name(name):
    if not name or len(name) > 64:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
