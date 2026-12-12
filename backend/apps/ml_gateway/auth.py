"""Проверка X-Service-Token для внутренних ручек."""
import os

from ninja.errors import HttpError

SERVICE_TOKEN = os.getenv("ML_SERVICE_TOKEN", "")


def verify_service_token(request) -> bool:
    token = request.headers.get("X-Service-Token", "")
    return bool(token and SERVICE_TOKEN and token == SERVICE_TOKEN)


def require_service_token(request):
    if not verify_service_token(request):
        raise HttpError(401, "Invalid service token")