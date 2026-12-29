# ID	Test scenario	Expected result
# 01	Obtain CSRF token	200
# 02	Login with valid credentials	200
# 03	Login with incorrect password	401
# 04	Login without CSRF token	403
# 05	Login with invalid CSRF token	403
# 06	Login from untrusted origin	403
# 07	Refresh token exposed in JSON	Absent
# 08	HttpOnly refresh cookie	Enabled
# 09	CSRF rotation after login	Secret changed
# 10	Authentication response caching	Disabled

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

User = get_user_model()


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.dummy.DummyCache",
        }
    }
)
class LoginSecurityTests(APITestCase):

    def setUp(self):

        # Enable real CSRF validation during testing.
        self.client = APIClient(enforce_csrf_checks=True)

        # Create a temporary test user.
        self.user = User.objects.create_user(
            username="test_editor",
            password="TestPassword123!",
        )

        # Authentication endpoints.
        self.csrf_url = reverse("accounts:csrf")
        self.login_url = reverse("accounts:login")

        # Valid login credentials.
        self.credentials = {
            "username": "test_editor",
            "password": "TestPassword123!",
        }

        # Initialize CSRF protection.
        response = self.client.get(self.csrf_url)
        self.csrf_token = response.data["csrfToken"]

        self.cookie_name = settings.JWT_REFRESH_COOKIE_NAME

    # ==========================================
    # Helper — Submit valid login request
    # ==========================================

    def login_request(self):
        return self.client.post(
            self.login_url,
            self.credentials,
            format="json",
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

    # ==========================================
    # TEST 1 — CSRF initialization
    # ==========================================

    def test_csrf_initialization(self):
        response = self.client.get(self.csrf_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("csrfToken", response.data)
        self.assertIn(settings.CSRF_COOKIE_NAME, response.cookies)

    # ==========================================
    # TEST 2 — Successful login
    # ==========================================

    def test_successful_login(self):
        response = self.login_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["access"])
        self.assertTrue(response.data["csrfToken"])

    # ==========================================
    # TEST 3 — Incorrect password
    # ==========================================

    def test_invalid_password(self):
        response = self.client.post(
            self.login_url,
            {
                "username": "test_editor",
                "password": "WrongPassword",
            },
            format="json",
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertNotIn(self.cookie_name, response.cookies)
        self.assertNotIn("access", response.data)

    # ==========================================
    # TEST 4 — Missing CSRF header
    # ==========================================

    def test_missing_csrf_token(self):
        response = self.client.post(
            self.login_url,
            self.credentials,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotIn(self.cookie_name, response.cookies)

    # ==========================================
    # TEST 5 — Invalid CSRF token
    # ==========================================

    def test_invalid_csrf_token(self):
        response = self.client.post(
            self.login_url,
            self.credentials,
            format="json",
            HTTP_X_CSRFTOKEN="A" * 64,
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotIn(self.cookie_name, response.cookies)

    # ==========================================
    # TEST 6 — Untrusted origin
    # ==========================================

    def test_untrusted_origin(self):
        response = self.client.post(
            self.login_url,
            self.credentials,
            format="json",
            HTTP_X_CSRFTOKEN=self.csrf_token,
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotIn(self.cookie_name, response.cookies)

    # ==========================================
    # TEST 7 — Prevent refresh token exposure
    # ==========================================

    def test_refresh_token_not_in_json(self):
        response = self.login_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(response.data),
            {"access", "csrfToken"},
        )

        refresh_token = response.cookies[self.cookie_name].value

        self.assertNotIn(refresh_token, response.content.decode())

    # ==========================================
    # TEST 8 — Refresh cookie security
    # ==========================================

    def test_refresh_cookie_security(self):
        response = self.login_request()

        self.assertIn(self.cookie_name, response.cookies)

        cookie = response.cookies[self.cookie_name]

        self.assertTrue(cookie.value)
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(cookie["path"], "/api/auth/")
        self.assertEqual(
            bool(cookie["secure"]),
            settings.JWT_REFRESH_COOKIE_SECURE,
        )
        self.assertEqual(
            int(cookie["max-age"]),
            settings.JWT_REFRESH_COOKIE_MAX_AGE,
        )

    # ==========================================
    # TEST 9 — CSRF secret rotation
    # ==========================================

    def test_csrf_rotation_after_login(self):
        old_secret = self.client.cookies[settings.CSRF_COOKIE_NAME].value

        response = self.login_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        new_secret = response.cookies[settings.CSRF_COOKIE_NAME].value

        self.assertNotEqual(old_secret, new_secret)

    # ==========================================
    # TEST 10 — Prevent authentication caching
    # ==========================================

    def test_login_response_not_cached(self):
        response = self.login_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("no-store", response["Cache-Control"])

        # ==========================================

    # Helper — Login before refreshing
    # ==========================================

    def prepare_refresh(self):
        response = self.login_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Use the rotated CSRF token after login.
        self.csrf_token = response.data["csrfToken"]

        self.refresh_url = reverse("accounts:refresh")

        return response.cookies[self.cookie_name].value

    # ==========================================
    # Helper — Submit refresh request
    # ==========================================

    def refresh_request(self):
        return self.client.post(
            self.refresh_url,
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

    # ==========================================
    # TEST 11 — Successful refresh
    # ==========================================

    def test_successful_refresh(self):
        self.prepare_refresh()

        response = self.refresh_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["access"])

    # ==========================================
    # TEST 12 — Missing refresh cookie
    # ==========================================

    def test_missing_refresh_cookie(self):
        self.prepare_refresh()

        del self.client.cookies[self.cookie_name]

        response = self.refresh_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ==========================================
    # TEST 13 — Invalid refresh token
    # ==========================================

    def test_invalid_refresh_token(self):
        self.prepare_refresh()

        self.client.cookies[self.cookie_name] = "invalid-token"

        response = self.refresh_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ==========================================
    # TEST 14 — Expired refresh token
    # ==========================================

    def test_expired_refresh_token(self):
        self.prepare_refresh()

        token = RefreshToken.for_user(self.user)

        # Simulate a token that already expired.
        token.set_exp(lifetime=timedelta(days=-1))

        self.client.cookies[self.cookie_name] = str(token)

        response = self.refresh_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ==========================================
    # TEST 15 — Missing CSRF header
    # ==========================================

    def test_refresh_without_csrf(self):
        self.prepare_refresh()

        response = self.client.post(self.refresh_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    # ==========================================
    # TEST 16 — Invalid CSRF token
    # ==========================================

    def test_refresh_invalid_csrf(self):
        self.prepare_refresh()

        response = self.client.post(
            self.refresh_url,
            HTTP_X_CSRFTOKEN="A" * 64,
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    # ==========================================
    # TEST 17 — Refresh token rotation
    # ==========================================

    def test_refresh_token_rotation(self):
        old_token = self.prepare_refresh()

        response = self.refresh_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        new_token = response.cookies[self.cookie_name].value

        self.assertNotEqual(old_token, new_token)

        # Confirm the new token works.
        second_response = self.refresh_request()

        self.assertEqual(
            second_response.status_code,
            status.HTTP_200_OK,
        )

    # ==========================================
    # TEST 18 — Prevent old token reuse
    # ==========================================

    def test_old_refresh_token_is_blacklisted(self):
        old_token = self.prepare_refresh()

        response = self.refresh_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Attempt to reuse the previous token.
        self.client.cookies[self.cookie_name] = old_token

        response = self.refresh_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        # Login
        # ↓
        # Refresh Token A
        # ↓
        # First refresh → 200 OK
        # ↓
        # Refresh Token B generated
        # Refresh Token A blacklisted
        # ↓
        # Reuse Token A → 401 Unauthorized

    # ==========================================
    # TEST 19 — Prevent refresh token exposure
    # ==========================================

    def test_refresh_response_hides_token(self):
        self.prepare_refresh()

        response = self.refresh_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(set(response.data), {"access"})

        refresh_token = response.cookies[self.cookie_name].value

        self.assertNotIn(
            refresh_token,
            response.content.decode(),
        )

    # ==========================================
    # TEST 20 — Preserve cookie security
    # ==========================================

    def test_rotated_cookie_security(self):
        self.prepare_refresh()

        response = self.refresh_request()

        cookie = response.cookies[self.cookie_name]

        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(cookie["path"], "/api/auth/")

        self.assertEqual(
            bool(cookie["secure"]),
            settings.JWT_REFRESH_COOKIE_SECURE,
        )

        self.assertEqual(
            int(cookie["max-age"]),
            settings.JWT_REFRESH_COOKIE_MAX_AGE,
        )

    # ==========================================
    # TEST 21 — Untrusted origin
    # ==========================================

    def test_refresh_untrusted_origin(self):
        self.prepare_refresh()

        response = self.client.post(
            self.refresh_url,
            HTTP_X_CSRFTOKEN=self.csrf_token,
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    # ==========================================
    # TEST 22 — Disabled user
    # ==========================================

    def test_disabled_user_cannot_refresh(self):
        self.prepare_refresh()

        self.user.is_active = False
        self.user.save(update_fields=["is_active"])

        response = self.refresh_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ==========================================
    # TEST 23 — Prevent response caching
    # ==========================================

    def test_refresh_response_not_cached(self):
        self.prepare_refresh()

        response = self.refresh_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("no-store", response["Cache-Control"])

        # ==========================================

    # Helper — Submit logout request
    # ==========================================

    def logout_request(self):
        return self.client.post(
            reverse("accounts:logout"),
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

    # ==========================================
    # TEST 24 — Successful logout
    # ==========================================

    def test_successful_logout(self):
        self.prepare_refresh()

        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertEqual(response.content, b"")

    # ==========================================
    # TEST 25 — Refresh cookie deletion
    # ==========================================

    def test_logout_deletes_refresh_cookie(self):
        self.prepare_refresh()

        response = self.logout_request()

        self.assertIn(self.cookie_name, response.cookies)

        cookie = response.cookies[self.cookie_name]

        self.assertEqual(cookie.value, "")
        self.assertEqual(int(cookie["max-age"]), 0)
        self.assertEqual(
            cookie["path"],
            settings.JWT_REFRESH_COOKIE_PATH,
        )

    # ==========================================
    # TEST 26 — Prevent token reuse after logout
    # ==========================================

    def test_logout_blacklists_refresh_token(self):
        old_token = self.prepare_refresh()

        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        # Simulate reuse of the previous token.
        self.client.cookies[self.cookie_name] = old_token

        response = self.refresh_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ==========================================
    # TEST 27 — Missing CSRF header
    # ==========================================

    def test_logout_without_csrf(self):
        self.prepare_refresh()

        response = self.client.post(
            reverse("accounts:logout"),
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Failed logout must preserve authentication.
        self.assertEqual(
            self.refresh_request().status_code,
            status.HTTP_200_OK,
        )

    # ==========================================
    # TEST 28 — Invalid CSRF token
    # ==========================================

    def test_logout_invalid_csrf(self):
        self.prepare_refresh()

        response = self.client.post(
            reverse("accounts:logout"),
            HTTP_X_CSRFTOKEN="A" * 64,
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    # ==========================================
    # TEST 29 — Untrusted origin
    # ==========================================

    def test_logout_untrusted_origin(self):
        self.prepare_refresh()

        response = self.client.post(
            reverse("accounts:logout"),
            HTTP_X_CSRFTOKEN=self.csrf_token,
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # The refresh token must remain valid.
        self.assertEqual(
            self.refresh_request().status_code,
            status.HTTP_200_OK,
        )

    # ==========================================
    # TEST 30 — Missing refresh cookie
    # ==========================================

    def test_logout_without_refresh_cookie(self):
        self.assertNotIn(
            self.cookie_name,
            self.client.cookies,
        )

        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

    # ==========================================
    # TEST 31 — Expired refresh token
    # ==========================================

    def test_logout_expired_refresh_token(self):
        token = RefreshToken.for_user(self.user)

        token.set_exp(lifetime=timedelta(days=-1))

        self.client.cookies[self.cookie_name] = str(token)

        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        self.assertEqual(
            int(response.cookies[self.cookie_name]["max-age"]),
            0,
        )

    # ==========================================
    # TEST 32 — Invalid refresh token
    # ==========================================

    def test_logout_invalid_refresh_token(self):
        self.client.cookies[self.cookie_name] = "invalid-token"

        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        self.assertEqual(
            int(response.cookies[self.cookie_name]["max-age"]),
            0,
        )

    # ==========================================
    # TEST 33 — Idempotent logout
    # ==========================================

    def test_repeated_logout(self):
        self.prepare_refresh()

        first_response = self.logout_request()
        second_response = self.logout_request()

        self.assertEqual(
            first_response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

    # ==========================================
    # TEST 34 — Prevent response caching
    # ==========================================

    def test_logout_response_not_cached(self):
        self.prepare_refresh()

        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        self.assertIn("no-store", response["Cache-Control"])

    # ==========================================
    # TEST 35 — Logout after refresh rotation
    # ==========================================

    def test_logout_after_refresh_rotation(self):
        original_token = self.prepare_refresh()

        # Generate a new refresh token.
        response = self.refresh_request()

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        rotated_token = response.cookies[self.cookie_name].value

        self.assertNotEqual(original_token, rotated_token)

        # Logout using the rotated token.
        response = self.logout_request()

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        # Both tokens must now be rejected.
        for token in (original_token, rotated_token):
            self.client.cookies[self.cookie_name] = token

            response = self.refresh_request()

            self.assertEqual(
                response.status_code,
                status.HTTP_401_UNAUTHORIZED,
            )

        # POST /api/auth/login/
        # ↓
        # Refresh Token A
        # ↓
        # POST /api/auth/refresh/
        # ↓
        # Token A blacklisted
        # Token B generated
        # ↓
        # POST /api/auth/logout/
        # ↓
        # Token B blacklisted
        # Cookie deleted
        # ↓
        # Reuse Token A → 401
        # Reuse Token B → 401

    # ==========================================
    # TEST 36 — Retired JWT endpoints
    # ==========================================

    def test_legacy_jwt_endpoints_disabled(self):
        legacy_endpoints = [
            "/api/token/",
            "/api/token/refresh/",
            "/api/token/verify/",
            "/api/token/blacklist/",
        ]

        for endpoint in legacy_endpoints:
            with self.subTest(endpoint=endpoint):
                response = self.client.post(
                    endpoint,
                    self.credentials,
                    format="json",
                )

                self.assertIn(
                    response.status_code,
                    [
                        status.HTTP_404_NOT_FOUND,
                        status.HTTP_405_METHOD_NOT_ALLOWED,
                    ],
                )

    # ==========================================
    # TEST 37 — Reject refresh token from JSON
    # ==========================================

    def test_refresh_rejects_json_token_without_cookie(self):
        refresh_token = self.prepare_refresh()

        # Remove the legitimate authentication cookie.
        del self.client.cookies[self.cookie_name]

        # Attempt to submit the token through JSON.
        response = self.client.post(
            self.refresh_url,
            {"refresh": refresh_token},
            format="json",
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        self.assertNotIn("access", response.data)

    # It verifies that our new refresh endpoint accepts the refresh token exclusively from the cookie.
    # ---------------------------------------------------------------
