from django.conf import settings
from django.contrib.auth import logout

from ads.models import TelegramAccount


class TelegramMiniAppMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def process_view(self, request, view, args, kwargs):
        link_id = request.session.get("telegram_link_id")
        if link_id and (
            not request.user.is_authenticated
            or not TelegramAccount.objects.filter(pk=link_id, user=request.user).exists()
        ):
            miniapp = request.session.get("telegram_miniapp", False)
            logout(request)
            if miniapp:
                request.session["telegram_miniapp"] = True

    def __call__(self, request):
        response = self.get_response(request)
        if not getattr(request, "session", {}).get("telegram_miniapp"):
            return response
        if not request.path.startswith(("/admin/", "/api/")):
            response.headers.pop("X-Frame-Options", None)
            response["Content-Security-Policy"] = "frame-ancestors 'self' https://web.telegram.org https://*.telegram.org"
        if request.is_secure():
            for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
                if name in response.cookies:
                    response.cookies[name]["samesite"] = "None"
                    response.cookies[name]["secure"] = True
        return response
