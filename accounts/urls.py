from django.urls import path

from .views import CSRFTokenView, LoginView, LogoutView, RefreshView

app_name = "accounts"

urlpatterns = [
    # Initialize CSRF protection
    path(
        "csrf/",
        CSRFTokenView.as_view(),
        name="csrf",
    ),
    # Secure JWT login
    path(
        "login/",
        LoginView.as_view(),
        name="login",
    ),
    # Secure JWT refresh
    path(
        "refresh/",
        RefreshView.as_view(),
        name="refresh",
    ),
    # Secure JWT logout
    path(
        "logout/",
        LogoutView.as_view(),
        name="logout",
    ),
]
