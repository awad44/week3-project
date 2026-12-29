from django.conf import settings
from django.http import HttpRequest, HttpResponse

# ==========================================
# Set Refresh Token Cookie
# Used during login and token rotation
# ==========================================


def set_refresh_cookie(
    response: HttpResponse,
    refresh_token: str,
) -> None:

    response.set_cookie(
        key=settings.JWT_REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=settings.JWT_REFRESH_COOKIE_MAX_AGE,
        httponly=settings.JWT_REFRESH_COOKIE_HTTPONLY,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        samesite=settings.JWT_REFRESH_COOKIE_SAMESITE,
        path=settings.JWT_REFRESH_COOKIE_PATH,
    )


# ==========================================
# Read Refresh Token Cookie
# Used during refresh and logout
# ==========================================


def get_refresh_cookie(request: HttpRequest) -> str | None:

    return request.COOKIES.get(settings.JWT_REFRESH_COOKIE_NAME)


# ==========================================
# Delete Refresh Token Cookie
# Used during logout
# ==========================================


def delete_refresh_cookie(response: HttpResponse) -> None:

    response.delete_cookie(
        key=settings.JWT_REFRESH_COOKIE_NAME,
        path=settings.JWT_REFRESH_COOKIE_PATH,
        samesite=settings.JWT_REFRESH_COOKIE_SAMESITE,
    )
