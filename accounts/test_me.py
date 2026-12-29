from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from tasks.models import Organization, OrganizationMembership


# Keep throttling counters from carrying over between tests.
@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}}
)
class CurrentUserTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.user = user_model.objects.create_user(username="player1")
        cls.other = user_model.objects.create_user(username="awad")
        cls.alpha = Organization.objects.create(name="Alpha")
        cls.beta = Organization.objects.create(name="Beta")

        # Create Beta first to check ordering by organization ID.
        for user, org, role in (
            (cls.user, cls.beta, "viewer"),
            (cls.user, cls.alpha, "manager"),
            (cls.other, cls.alpha, "editor"),
        ):
            OrganizationMembership.objects.create(
                user=user, organization=org, role=role
            )

    def setUp(self):
        self.url = reverse("current-user", kwargs={"version": "v1"})
        self.token = AccessToken.for_user(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.token}")

        # TEST 01 — Missing access token

    def test_missing_token(self):
        self.client.credentials()
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["error"]["code"], "unauthorized")

    # TEST 02 — Expired access token
    def test_expired_token(self):
        self.token.set_exp(lifetime=timedelta(minutes=-5))

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.token}")

        self.assertEqual(self.client.get(self.url).status_code, 401)

    # TEST 03 — Refresh token cannot authenticate API requests
    def test_refresh_token_cannot_replace_access_token(self):
        refresh = RefreshToken.for_user(self.user)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh}")

        self.assertEqual(self.client.get(self.url).status_code, 401)

        # TEST 04 — Correct user information and roles in both API versions

    def test_profile_and_roles_in_both_versions(self):

        # Exact equality also catches extra fields and other users' roles.
        expected = {
            "id": self.user.pk,
            "username": "player1",
            "memberships": [
                {
                    "organization_id": self.alpha.pk,
                    "organization_name": "Alpha",
                    "role": "manager",
                },
                {
                    "organization_id": self.beta.pk,
                    "organization_name": "Beta",
                    "role": "viewer",
                },
            ],
        }

        for version in ("v1", "v2"):
            with self.subTest(version=version):
                url = reverse("current-user", kwargs={"version": version})
                response = self.client.get(url)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), expected)
                self.assertEqual(response["Cache-Control"], "no-store")

    # TEST 05 — Authenticated user without memberships
    def test_no_memberships(self):
        self.user.organization_memberships.all().delete()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["memberships"], [])

        # TEST 06 — Prevent accessing another user's profile

    def test_query_cannot_select_another_user(self):
        response = self.client.get(
            self.url,
            {"user_id": self.other.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.user.pk)

    # TEST 07 — Organization selection must not hide memberships
    def test_organization_header_does_not_hide_memberships(self):
        response = self.client.get(
            self.url,
            HTTP_X_ORGANIZATION_ID=str(self.beta.pk),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["memberships"]), 2)

        # TEST 08 — Role changes appear with the existing JWT

    def test_role_change_visible_with_same_token(self):
        self.user.organization_memberships.filter(organization=self.alpha).update(
            role="editor"
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["memberships"][0]["role"],
            "editor",
        )

    # TEST 09 — Revoked membership disappears
    def test_revoked_membership_disappears(self):
        self.user.organization_memberships.filter(organization=self.beta).delete()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        ids = [m["organization_id"] for m in response.data["memberships"]]

        self.assertEqual(ids, [self.alpha.pk])

        # TEST 10 — Reject unsupported write operations

    def test_write_methods_are_rejected(self):

        for method in ("post", "put", "patch", "delete"):

            with self.subTest(method=method):

                response = getattr(self.client, method)(self.url)

                self.assertEqual(response.status_code, 405)
