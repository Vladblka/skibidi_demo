from ninja.security import HttpBearer

from .models import AuthToken


class TokenAuth(HttpBearer):
    def authenticate(self, request, token):
        try:
            t = AuthToken.objects.select_related(
                "user", "user__company"
            ).get(key=token)
        except AuthToken.DoesNotExist:
            return None
        if not t.is_valid():
            return None
        return t.user