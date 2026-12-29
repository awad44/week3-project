"""Organization selection in the resolver and API endpoints."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.exceptions import (
    NotAuthenticated,
    PermissionDenied,
    ValidationError,
)
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, APITestCase, force_authenticate

from projectapp.models import Project

from .models import Organization, OrganizationMembership, Task
from .tenancy import ORGANIZATION_HEADER, get_active_membership

Role = OrganizationMembership.Role


class ActiveMembershipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.user = User.objects.create_user(username="member")
        cls.other = User.objects.create_user(username="other")
        cls.alpha = Organization.objects.create(name="Alpha")
        cls.beta = Organization.objects.create(name="Beta")
        cls.membership = OrganizationMembership.objects.create(
            user=cls.user, organization=cls.alpha, role=Role.MANAGER
        )

    def request_for(self, user, header=None):
        headers = {} if header is None else {ORGANIZATION_HEADER: str(header)}
        request = APIRequestFactory().get("/api/v2/tasks/", headers=headers)
        if user is not None:
            force_authenticate(request, user=user)
        return Request(request)

    def join_beta(self):
        return OrganizationMembership.objects.create(
            user=self.user, organization=self.beta, role=Role.VIEWER
        )

    def test_anonymous_user_is_rejected_before_header_validation(self):
        with self.assertRaises(NotAuthenticated):
            get_active_membership(self.request_for(None, "invalid"))

    def test_inactive_user_is_rejected(self):
        self.user.is_active = False
        with self.assertRaises(NotAuthenticated):
            get_active_membership(self.request_for(self.user))

    def test_single_membership_needs_no_header(self):
        self.assertEqual(
            get_active_membership(self.request_for(self.user)), self.membership
        )

    def test_no_membership_is_forbidden(self):
        with self.assertRaises(PermissionDenied):
            get_active_membership(self.request_for(self.other))

    def test_multiple_memberships_require_header(self):
        self.join_beta()
        with self.assertRaises(ValidationError) as error:
            get_active_membership(self.request_for(self.user))
        self.assertIn(ORGANIZATION_HEADER, error.exception.detail)

    def test_each_request_gets_the_selected_organization_and_role(self):
        self.join_beta()
        for org, role in ((self.beta, Role.VIEWER), (self.alpha, Role.MANAGER)):
            with self.subTest(organization=org.name):
                membership = get_active_membership(self.request_for(self.user, org.pk))
                self.assertEqual(membership.organization, org)
                self.assertEqual(membership.role, role)

    def test_invalid_header_never_falls_back_to_single_membership(self):
        for value in (
            "",
            " ",
            "abc",
            "0",
            "-1",
            "+1",
            "1.5",
            "1,2",
            "1_0",
            "１２",
            2**63,
            "9" * 5000,
        ):
            with self.subTest(header=str(value)[:25]):
                request = self.request_for(self.user, value)
                with self.assertNumQueries(0), self.assertRaises(
                    ValidationError
                ) as error:
                    get_active_membership(request)
                self.assertIn(ORGANIZATION_HEADER, error.exception.detail)

    def test_nonmember_and_missing_organization_have_identical_errors(self):
        OrganizationMembership.objects.create(user=self.other, organization=self.beta)
        with self.assertRaises(PermissionDenied) as foreign:
            get_active_membership(self.request_for(self.user, self.beta.pk))
        with self.assertRaises(PermissionDenied) as missing:
            get_active_membership(self.request_for(self.user, 2**63 - 1))
        self.assertEqual(foreign.exception.detail, missing.exception.detail)

    def test_superuser_still_needs_membership(self):
        self.other.is_superuser = True
        with self.assertRaises(PermissionDenied):
            get_active_membership(self.request_for(self.other, self.alpha.pk))

    def test_repeated_calls_and_organization_access_use_one_query(self):
        request = self.request_for(self.user, self.alpha.pk)
        with self.assertNumQueries(1):
            first = get_active_membership(request)
            self.assertEqual(first.organization.name, "Alpha")
            self.assertIs(get_active_membership(request), first)

    def test_next_request_sees_revocation(self):
        get_active_membership(self.request_for(self.user, self.alpha.pk))
        self.membership.delete()
        with self.assertRaises(PermissionDenied):
            get_active_membership(self.request_for(self.user, self.alpha.pk))

    def test_cached_membership_is_bound_to_the_user(self):
        request = self.request_for(self.user, self.alpha.pk)
        get_active_membership(request)
        request.user = self.other
        with self.assertRaises(PermissionDenied):
            get_active_membership(request)


class OrganizationSelectionAPITests(APITestCase):
    """Check organization selection through the actual task and project routes."""

    @classmethod
    def setUpTestData(cls):
        # Access comes only from the active membership.
        cls.user = get_user_model().objects.create_user(username="team_editor")

        cls.alpha = Organization.objects.create(name="Alpha")
        cls.beta = Organization.objects.create(name="Beta")

        # Give this user an editor membership in each organization.
        for org in (cls.alpha, cls.beta):
            OrganizationMembership.objects.create(
                user=cls.user, organization=org, role=Role.EDITOR
            )

            # Create a project and a task in the same organization.
            project = Project.objects.create(
                organization=org, name=org.name, created_by=cls.user
            )
            Task.objects.create(
                organization=org, owner=cls.user, project=project, title=org.name
            )

    def setUp(self):
        cache.clear()
        self.client.force_authenticate(user=self.user)
        self.beta_headers = {ORGANIZATION_HEADER: str(self.beta.pk)}

    def test_switching_scopes_both_lists_and_details(self):
        for resource in ("tasks", "projects"):
            url = f"/api/v2/{resource}/"
            with self.subTest(resource=resource):
                self.assertEqual(self.client.get(url).status_code, 400)
                response = self.client.get(url, headers=self.beta_headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["count"], 1)
                beta_record = response.data["results"][0]
                self.assertEqual(beta_record["organization_id"], self.beta.pk)
                detail = f"{url}{beta_record['id']}/"
                response = self.client.get(
                    detail, headers={ORGANIZATION_HEADER: str(self.alpha.pk)}
                )
                self.assertEqual(response.status_code, 404)

    def test_creating_project_and_task_uses_selected_organization(self):
        response = self.client.post(
            "/api/v1/projects/",
            {"name": "Beta release"},
            format="json",
            headers=self.beta_headers,
        )
        self.assertEqual(response.status_code, 201)
        project = Project.objects.get(pk=response.data["id"])
        self.assertEqual(project.organization_id, self.beta.pk)
        response = self.client.post(
            "/api/v1/tasks/",
            {"title": "Ship release", "project": project.pk},
            format="json",
            headers=self.beta_headers,
        )
        self.assertEqual(response.status_code, 201)
        task = Task.objects.get(pk=response.data["id"])
        self.assertEqual(task.organization_id, self.beta.pk)
        self.assertEqual(task.project_id, project.pk)

    def test_other_membership_does_not_allow_cross_organization_assignment(self):
        alpha_project = Project.objects.get(organization=self.alpha)
        beta_task = Task.objects.get(organization=self.beta)
        original_project = beta_task.project_id
        response = self.client.post(
            "/api/v2/tasks/",
            {"title": "Wrong project", "project": alpha_project.pk},
            format="json",
            headers=self.beta_headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Task.objects.filter(title="Wrong project").exists())
        response = self.client.patch(
            f"/api/v2/tasks/{beta_task.pk}/",
            {"project": alpha_project.pk},
            format="json",
            headers=self.beta_headers,
        )
        self.assertEqual(response.status_code, 400)
        beta_task.refresh_from_db()
        self.assertEqual(beta_task.project_id, original_project)

    def test_project_retry_is_scoped_to_selected_organization(self):
        ids = []
        for org in (self.alpha, self.beta):
            headers = {
                ORGANIZATION_HEADER: str(org.pk),
                "Idempotency-Key": "shared-key",
            }
            for replay in ("false", "true"):
                response = self.client.post(
                    "/api/v2/projects/",
                    {"name": "Team release"},
                    format="json",
                    headers=headers,
                )
                self.assertEqual(response.status_code, 201)
                self.assertEqual(response["Idempotency-Replayed"], replay)
                self.assertEqual(response.data["organization_id"], org.pk)
                ids.append(response.data["id"])
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[2], ids[3])
        self.assertNotEqual(ids[0], ids[2])
