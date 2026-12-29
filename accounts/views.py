from django.contrib.auth import get_user_model
from django.middleware.csrf import get_token, rotate_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .cookies import delete_refresh_cookie, get_refresh_cookie, set_refresh_cookie
from .serializers import CurrentUserSerializer


class CSRFTokenView(APIView):

    # Allow users to initialize CSRF before login
    authentication_classes = ()
    permission_classes = (AllowAny,)  # 	Allows access before login

    @extend_schema(
        summary="Initialize CSRF protection",
        description=(
            "Generate a CSRF token and initialize the CSRF "
            "cookie for browser authentication requests."
        ),
        tags=["Authentication"],
        responses={
            200: inline_serializer(
                name="CSRFTokenResponse",
                fields={
                    "csrfToken": serializers.CharField(),
                },
            )
        },
    )
    # GET /api/auth/csrf/
    def get(self, request):

        csrf_token = get_token(request)

        return Response(
            {"csrfToken": csrf_token},
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )


# ==========================================
# Secure JWT Login
# ==========================================


# Forces Django to validate CSRF before processing login.
@method_decorator(csrf_protect, name="dispatch")
class LoginView(TokenObtainPairView):

    # Allow login without an existing JWT.
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Login",
        description=(
            "Authenticate using username and password. "
            "Return an access token in the response body "
            "and store the refresh token in an HttpOnly cookie. "
            "A valid CSRF token is required."
        ),
        tags=["Authentication"],
        request=TokenObtainPairSerializer,
        responses={
            200: inline_serializer(
                name="LoginResponse",
                fields={
                    "access": serializers.CharField(),
                    "csrfToken": serializers.CharField(),
                },
            ),
            400: None,
            401: None,
            403: None,
            429: None,
        },
    )
    # POST /api/auth/login/
    def post(self, request, *args, **kwargs):

        # Validate credentials and generate JWT tokens.
        response = super().post(request, *args, **kwargs)

        # Remove refresh token from the JSON response.
        refresh_token = response.data.pop("refresh")

        # Store refresh token inside an HttpOnly cookie.
        set_refresh_cookie(response, refresh_token)

        # Generate a new CSRF secret after login.
        rotate_token(request)

        # Return the new masked CSRF token to React.
        response.data["csrfToken"] = get_token(request)

        # Prevent caching sensitive authentication data.
        response["Cache-Control"] = "no-store"

        return response


# ==========================================
# Secure JWT Refresh
# ==========================================


# Forces Django to validate CSRF before processing login.
@method_decorator(csrf_protect, name="dispatch")
# Why inherit from TokenRefreshView ->We reuse Simple JWT's existing serializer and token validation logic.
class RefreshView(TokenRefreshView):

    # An expired access token must not prevent refresh.
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Refresh access token",
        description=(
            "Generate a new access token using the refresh "
            "token stored in an HttpOnly cookie. "
            "Rotate the refresh token and blacklist the old one. "
            "A valid CSRF token is required."
        ),
        tags=["Authentication"],
        request=None,
        responses={
            200: inline_serializer(
                name="RefreshResponse",
                fields={
                    "access": serializers.CharField(),
                },
            ),
            401: None,
            403: None,
            429: None,
        },
    )
    # POST /api/auth/refresh/
    def post(self, request, *args, **kwargs):

        # 1. Read refresh token from the HttpOnly cookie.
        refresh_token = get_refresh_cookie(request)

        # 2. Reject requests without a refresh cookie.
        if not refresh_token:
            raise InvalidToken("Refresh token is missing.")

        # 3. Pass the cookie token to Simple JWT.
        serializer = self.get_serializer(data={"refresh": refresh_token})

        # 4. Validate the token and perform rotation.

        try:
            serializer.is_valid(raise_exception=True)
            # - Token validation.
            # - Expiration checking.
            # - Blacklist checking.
            # - User validation.
            # - New access token generation.
            # - Old refresh token blacklisting.
            # - New refresh token generation.

        except (TokenError, get_user_model().DoesNotExist) as exc:
            raise InvalidToken("Invalid or expired refresh token.") from exc

        # 5. Return only the new access token.
        response = Response(
            {
                "access": serializer.validated_data["access"],
            },
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )

        # 6. Store the rotated refresh token.
        new_refresh_token = serializer.validated_data.get("refresh")

        if new_refresh_token:
            set_refresh_cookie(response, new_refresh_token)

        return response


# ==========================================
# Secure JWT Logout
# ==========================================


# Forces Django to validate CSRF before processing login.
@method_decorator(csrf_protect, name="dispatch")
class LogoutView(APIView):

    # Allow logout even when the access token has expired.
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        summary="Logout",
        description=(
            "Blacklist the current refresh token and "
            "delete the HttpOnly refresh cookie. "
            "A valid CSRF token is required. "
            "Repeated logout requests are supported."
        ),
        tags=["Authentication"],
        request=None,
        responses={
            204: None,
            403: None,
            429: None,
        },
    )
    # POST /api/auth/logout/
    def post(self, request, *args, **kwargs):

        # 1. Read the refresh token from the cookie.
        refresh_token = get_refresh_cookie(request)

        # 2. Blacklist the refresh token if available.
        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                token.blacklist()

            except TokenError:
                # Expired, invalid or already blacklisted.
                # Continue clearing the browser cookie.
                pass

        # 3. Return a successful empty response.
        response = Response(
            status=status.HTTP_204_NO_CONTENT,
            headers={"Cache-Control": "no-store"},
        )

        # 4. Remove the refresh cookie from the browser.
        delete_refresh_cookie(response)

        return response


# ==========================================
# Current User Information
# ==========================================


class CurrentUserView(APIView):

    # Authenticate using the JWT access token.
    authentication_classes = (JWTAuthentication,)

    # Only authenticated users can access this endpoint.
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="Retrieve current user",
        description=(
            "Return the authenticated user's information, "
            "organization memberships and organization-specific roles."
        ),
        tags=["Accounts"],
        responses={
            200: CurrentUserSerializer,
            401: None,
            429: None,
        },
    )
    # GET /api/v1/me/
    def get(self, request, *args, **kwargs):

        # Always retrieve the authenticated user.
        serializer = CurrentUserSerializer(request.user)

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )
