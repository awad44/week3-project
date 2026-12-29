"""Exercise organization-specific roles through authenticated API requests."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from projectapp.models import Project
from tasks.models import Organization, OrganizationMembership, Task

Role = OrganizationMembership.Role


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "organization-rbac-tests",
        }
    }
)
class OrganizationRBACTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        # 1. One user has different roles in two organizations.
        User = get_user_model()
        cls.user = User.objects.create_user(username="multi_member")
        cls.peer = User.objects.create_user(username="alpha_peer")
        cls.alpha = Organization.objects.create(name="Alpha")
        cls.beta = Organization.objects.create(name="Beta")
        cls.alpha_member = OrganizationMembership.objects.create(
            user=cls.user, organization=cls.alpha, role=Role.MANAGER
        )
        cls.beta_member = OrganizationMembership.objects.create(
            user=cls.user, organization=cls.beta, role=Role.VIEWER
        )
        OrganizationMembership.objects.create(
            user=cls.peer, organization=cls.alpha, role=Role.EDITOR
        )

        # 2. The manager owns no Alpha records. The viewer owns both Beta records.
        cls.alpha_project = Project.objects.create(
            organization=cls.alpha, created_by=cls.peer, name="Alpha website"
        )
        cls.beta_project = Project.objects.create(
            organization=cls.beta, created_by=cls.user, name="Beta research"
        )
        cls.alpha_task = Task.objects.create(
            organization=cls.alpha,
            owner=cls.peer,
            project=cls.alpha_project,
            title="Alpha work",
            description="Finished the Alpha website review.",
            completed=True,
        )
        cls.beta_task = Task.objects.create(
            organization=cls.beta,
            owner=cls.user,
            project=cls.beta_project,
            title="Beta work",
        )

    def setUp(self):
        # Keep the same JWT when switching organizations within each test.
        cache.clear()
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}"
        )
        self.alpha_headers = {"X-Organization-ID": str(self.alpha.pk)}
        self.beta_headers = {"X-Organization-ID": str(self.beta.pk)}
        self.alpha_task_url = f"/api/v2/tasks/{self.alpha_task.pk}/"
        self.beta_task_url = f"/api/v2/tasks/{self.beta_task.pk}/"
        self.alpha_project_url = f"/api/v2/projects/{self.alpha_project.pk}/"
        self.beta_project_url = f"/api/v2/projects/{self.beta_project.pk}/"

    def patch(self, url, data, headers):
        return self.client.patch(url, data, format="json", headers=headers)

    # 1. Switching the header changes permissions without issuing another JWT.
    def test_manager_in_alpha_is_viewer_in_beta(self):
        for url, headers, expected in (
            (self.alpha_task_url, self.alpha_headers, 200),
            (self.beta_task_url, self.beta_headers, 403),
            (self.alpha_task_url, self.alpha_headers, 200),
        ):
            response = self.patch(url, {"title": "Updated task"}, headers)
            self.assertEqual(response.status_code, expected)
        self.alpha_task.refresh_from_db()
        self.beta_task.refresh_from_db()
        self.assertEqual(self.alpha_task.title, "Updated task")
        self.assertEqual(self.beta_task.title, "Beta work")

    # 2. A viewer can read both resources in the selected organization.
    def test_viewer_can_read_beta_records(self):
        for url in (self.beta_task_url, self.beta_project_url):
            response = self.client.get(url, headers=self.beta_headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["organization_id"], self.beta.pk)

    # 3. A viewer cannot create tasks or projects.
    def test_viewer_cannot_create(self):
        for url, data in (
            ("/api/v2/tasks/", {"title": "New task", "project": self.beta_project.pk}),
            ("/api/v2/projects/", {"name": "New project"}),
        ):
            response = self.client.post(
                url, data, format="json", headers=self.beta_headers
            )
            self.assertEqual(response.status_code, 403)
        self.assertEqual(Project.objects.filter(organization=self.beta).count(), 1)
        self.assertEqual(Task.objects.filter(organization=self.beta).count(), 1)

    # 4. Even the creator loses write access after becoming a viewer.
    def test_viewer_cannot_replace_or_delete_owned_records(self):
        for url, data in (
            (
                self.beta_task_url,
                {"title": "Replaced", "project": self.beta_project.pk},
            ),
            (self.beta_project_url, {"name": "Replaced"}),
        ):
            response = self.client.put(
                url, data, format="json", headers=self.beta_headers
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(
                self.client.delete(url, headers=self.beta_headers).status_code, 403
            )
        self.beta_project.refresh_from_db()
        self.beta_task.refresh_from_db()
        self.assertEqual(self.beta_project.name, "Beta research")
        self.assertEqual(self.beta_task.title, "Beta work")

    # 5. Manager permissions cannot cross the active organization boundary.
    def test_alpha_manager_cannot_modify_beta_by_id(self):
        for url, data in (
            (self.beta_task_url, {"title": "Wrong organization"}),
            (self.beta_project_url, {"name": "Wrong organization"}),
        ):
            self.assertEqual(self.patch(url, data, self.alpha_headers).status_code, 404)
            self.assertEqual(
                self.client.delete(url, headers=self.alpha_headers).status_code, 404
            )
        self.beta_project.refresh_from_db()
        self.beta_task.refresh_from_db()
        self.assertEqual(self.beta_project.name, "Beta research")
        self.assertEqual(self.beta_task.title, "Beta work")

    # 6. Managers can edit other users' projects, but a nonempty project is protected.
    def test_manager_must_delete_tasks_before_project(self):
        response = self.patch(
            self.alpha_project_url, {"name": "Alpha updated"}, self.alpha_headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.delete(
                self.alpha_project_url, headers=self.alpha_headers
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.delete(
                self.alpha_task_url, headers=self.alpha_headers
            ).status_code,
            204,
        )
        self.assertEqual(
            self.client.delete(
                self.alpha_project_url, headers=self.alpha_headers
            ).status_code,
            204,
        )
        self.assertFalse(Project.objects.filter(pk=self.alpha_project.pk).exists())

    # 7. The next request must immediately respect a role downgrade.
    def test_demotion_removes_write_access(self):
        data = {"name": "First change"}
        self.assertEqual(
            self.patch(self.alpha_project_url, data, self.alpha_headers).status_code,
            200,
        )
        self.alpha_member.role = Role.VIEWER
        self.alpha_member.save(update_fields=["role"])
        response = self.patch(
            self.alpha_project_url, {"name": "Second change"}, self.alpha_headers
        )
        self.assertEqual(response.status_code, 403)
        self.alpha_project.refresh_from_db()
        self.assertEqual(self.alpha_project.name, "First change")

    # 8. An explicit revoked selection must never fall back to another membership.
    def test_revoked_membership_is_rejected(self):
        self.assertEqual(
            self.client.get(self.beta_task_url, headers=self.beta_headers).status_code,
            200,
        )
        self.beta_member.delete()
        self.assertEqual(
            self.client.get(self.beta_task_url, headers=self.beta_headers).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                self.alpha_task_url, headers=self.alpha_headers
            ).status_code,
            200,
        )

    # 9. Editor access depends on ownership in both apps.
    def test_editor_can_update_own_records_only(self):
        OrganizationMembership.objects.filter(user=self.user).update(role=Role.EDITOR)
        for url, headers, data, expected in (
            (self.beta_task_url, self.beta_headers, {"title": "Edited task"}, 200),
            (self.beta_project_url, self.beta_headers, {"name": "Edited project"}, 200),
            (
                self.alpha_project_url,
                self.alpha_headers,
                {"name": "Other project"},
                403,
            ),
        ):
            self.assertEqual(self.patch(url, data, headers).status_code, expected)
        self.alpha_project.refresh_from_db()
        self.assertEqual(self.alpha_project.name, "Alpha website")

    # 10. A legacy global group must not grant local manager rights.
    def test_global_group_cannot_override_viewer(self):
        group = Group.objects.create(name="TaskManagers")
        group.permissions.add(
            *Permission.objects.filter(codename__in=["change_task", "change_project"])
        )
        self.user.groups.add(group)
        self.assertTrue(self.user.has_perm("tasks.change_task"))
        self.assertTrue(self.user.has_perm("projectapp.change_project"))
        for url, data in (
            (self.beta_task_url, {"title": "Denied task"}),
            (self.beta_project_url, {"name": "Denied project"}),
        ):
            self.assertEqual(self.patch(url, data, self.beta_headers).status_code, 403)

    # 11. Django admin privileges do not override an API membership role.
    def test_superuser_still_obeys_viewer_role(self):
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save(update_fields=["is_staff", "is_superuser"])
        for url in (self.beta_task_url, self.beta_project_url):
            self.assertEqual(
                self.client.delete(url, headers=self.beta_headers).status_code, 403
            )

    # 12. An organization outside both memberships must be rejected before creation.
    def test_nonmember_cannot_create_in_third_organization(self):
        gamma = Organization.objects.create(name="Gamma")
        headers = {"X-Organization-ID": str(gamma.pk)}
        for url, data in (
            ("/api/v1/projects/", {"name": "Forbidden project"}),
            (
                "/api/v1/tasks/",
                {"title": "Forbidden task", "project": self.alpha_project.pk},
            ),
        ):
            response = self.client.post(url, data, format="json", headers=headers)
            self.assertEqual(response.status_code, 403)
        self.assertFalse(Project.objects.filter(organization=gamma).exists())
        self.assertFalse(Task.objects.filter(organization=gamma).exists())
