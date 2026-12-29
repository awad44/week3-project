"""Check which requests may reuse a saved task or project response."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from projectapp.models import Project, ProjectCreateIdempotency
from tasks.models import (
    Organization,
    OrganizationMembership,
    Task,
    TaskCreateIdempotency,
)

Role = OrganizationMembership.Role


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "idempotency-isolation-tests",
        }
    }
)
class IdempotencyIsolationTests(APITestCase):
    # Deliberately reuse one key to test each boundary.
    key = "release-001"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.user = User.objects.create_user(username="release_editor")
        cls.peer = User.objects.create_user(username="second_editor")
        cls.alpha = Organization.objects.create(name="Alpha")
        cls.beta = Organization.objects.create(name="Beta")

        # Each task needs a project from the selected organization.
        for org in (cls.alpha, cls.beta):
            OrganizationMembership.objects.create(
                user=cls.user, organization=org, role=Role.EDITOR
            )
            Project.objects.create(
                name="Website", organization=org, created_by=cls.user
            )

        OrganizationMembership.objects.create(
            user=cls.peer, organization=cls.alpha, role=Role.EDITOR
        )

    def setUp(self):
        cache.clear()
        self.authenticate(self.user)
        self.alpha_data = {
            "title": "Test release",
            "project": self.alpha.projects.get().pk,
        }
        self.beta_data = {
            "title": "Test release",
            "project": self.beta.projects.get().pk,
        }

    def authenticate(self, user):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}"
        )

    def submit(self, resource, org, data):
        return self.client.post(
            f"/api/v2/{resource}/",
            data,
            format="json",
            headers={"X-Organization-ID": str(org.pk), "Idempotency-Key": self.key},
        )

    def assert_created(self, response, org, *, replayed):
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            response["Idempotency-Replayed"], "true" if replayed else "false"
        )
        self.assertEqual(response.data["organization_id"], org.pk)

    # 1. Create in both organizations, then retry in reverse order.
    def test_task_retries_are_isolated_by_organization(self):
        alpha = self.submit("tasks", self.alpha, self.alpha_data)
        beta = self.submit("tasks", self.beta, self.beta_data)
        self.assert_created(alpha, self.alpha, replayed=False)
        self.assert_created(beta, self.beta, replayed=False)
        self.assertNotEqual(alpha.data["id"], beta.data["id"])

        for org, data, original in (
            (self.beta, self.beta_data, beta),
            (self.alpha, self.alpha_data, alpha),
        ):
            retry = self.submit("tasks", org, data)
            self.assert_created(retry, org, replayed=True)
            self.assertEqual(retry.data, original.data)
            self.assertEqual(Task.objects.filter(organization=org).count(), 1)
            record = TaskCreateIdempotency.objects.get(
                user=self.user, organization=org, key=self.key
            )
            self.assertEqual(record.response_payload, original.data)

    # 2. A conflict in Alpha must not overwrite either organization's response.
    def test_project_conflict_is_local_to_one_organization(self):
        first = self.submit("projects", self.alpha, {"name": "Alpha release"})
        self.assert_created(first, self.alpha, replayed=False)
        changed = {"name": "Beta release"}
        conflict = self.submit("projects", self.alpha, changed)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.data["error"]["code"], "idempotency_conflict")
        second = self.submit("projects", self.beta, changed)
        self.assert_created(second, self.beta, replayed=False)
        retry = self.submit("projects", self.alpha, {"name": "Alpha release"})
        self.assert_created(retry, self.alpha, replayed=True)
        self.assertEqual(retry.data, first.data)
        self.assertEqual(
            ProjectCreateIdempotency.objects.filter(key=self.key).count(), 2
        )
        self.assertFalse(self.alpha.projects.filter(name="Beta release").exists())

    # 3. A changed task body must leave the original result intact.
    def test_changed_task_returns_conflict(self):
        original = self.submit("tasks", self.alpha, self.alpha_data)
        self.assert_created(original, self.alpha, replayed=False)
        changed = {**self.alpha_data, "title": "Changed title"}
        conflict = self.submit("tasks", self.alpha, changed)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.data["error"]["code"], "idempotency_conflict")
        retry = self.submit("tasks", self.alpha, self.alpha_data)
        self.assert_created(retry, self.alpha, replayed=True)
        self.assertEqual(retry.data, original.data)
        self.assertEqual(Task.objects.get().title, self.alpha_data["title"])

    # 4. Two users may use the same key in the same organization.
    def test_different_users_get_their_own_tasks(self):
        for user in (self.user, self.peer):
            self.authenticate(user)
            response = self.submit("tasks", self.alpha, self.alpha_data)
            self.assert_created(response, self.alpha, replayed=False)
            self.assertEqual(response.data["owner_id"], user.pk)
        self.assertEqual(Task.objects.count(), 2)

    # 5. Projects and tasks store their keys in separate tables.
    def test_project_and_task_keys_are_independent(self):
        project = self.submit("projects", self.alpha, {"name": "Release"})
        self.assert_created(project, self.alpha, replayed=False)
        data = {"title": "Review release", "project": project.data["id"]}
        task = self.submit("tasks", self.alpha, data)
        self.assert_created(task, self.alpha, replayed=False)
        self.assertEqual(task.data["project"], project.data["id"])

    # 6. A rejected project ID must not consume the key.
    def test_invalid_assignment_does_not_reserve_key(self):
        invalid = self.submit("tasks", self.beta, self.alpha_data)
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(TaskCreateIdempotency.objects.filter(key=self.key).exists())
        valid = self.submit("tasks", self.beta, self.beta_data)
        self.assert_created(valid, self.beta, replayed=False)
        self.assertEqual(Task.objects.count(), 1)

    # 7. An earlier success must not bypass a later role downgrade.
    def test_viewer_cannot_replay_previous_task_creation(self):
        first = self.submit("tasks", self.alpha, self.alpha_data)
        self.assert_created(first, self.alpha, replayed=False)
        OrganizationMembership.objects.filter(
            user=self.user, organization=self.alpha
        ).update(role=Role.VIEWER)
        denied = self.submit("tasks", self.alpha, self.alpha_data)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("Idempotency-Replayed", denied.headers)
        self.assertEqual(Task.objects.count(), 1)

    # 8. An explicit revoked organization must never fall back to the other one.
    def test_revoked_member_cannot_replay_project_creation(self):
        data = {"name": "Private release"}
        first = self.submit("projects", self.beta, data)
        self.assert_created(first, self.beta, replayed=False)
        OrganizationMembership.objects.get(
            user=self.user, organization=self.beta
        ).delete()
        denied = self.submit("projects", self.beta, data)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("Idempotency-Replayed", denied.headers)
        self.assertEqual(Project.objects.filter(name=data["name"]).count(), 1)
