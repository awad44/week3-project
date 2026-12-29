"""Membership model tests. API authorization is covered separately."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase

from tasks.models import Organization, OrganizationMembership

Role = OrganizationMembership.Role


class OrganizationMembershipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Django creates these records only in the test database.
        User = get_user_model()
        cls.user = User.objects.create_user(username="member")
        cls.other_user = User.objects.create_user(username="other_member")
        cls.alpha = Organization.objects.create(name="Alpha")
        cls.beta = Organization.objects.create(name="Beta")
        cls.alpha_membership = OrganizationMembership.objects.create(
            user=cls.user,
            organization=cls.alpha,
            role=Role.MANAGER,
        )

    # 1. One user can join multiple organizations.
    def test_user_can_join_two_organizations(self):
        OrganizationMembership.objects.create(
            user=self.user, organization=self.beta, role=Role.EDITOR
        )
        memberships = self.user.organization_memberships.all()
        self.assertCountEqual(
            memberships.values_list("organization_id", "role"),
            [(self.alpha.pk, Role.MANAGER), (self.beta.pk, Role.EDITOR)],
        )

    # 2. One organization can have multiple users.
    def test_organization_can_have_two_users(self):
        OrganizationMembership.objects.create(
            user=self.other_user, organization=self.alpha
        )
        self.assertCountEqual(
            self.alpha.memberships.values_list("user_id", flat=True),
            [self.user.pk, self.other_user.pk],
        )

    # 3. Changing a role cannot create a second membership for the same pair.
    def test_database_rejects_duplicate_membership(self):
        # Roll back the failed insert before querying again.
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMembership.objects.create(
                user=self.user, organization=self.alpha, role=Role.EDITOR
            )
        self.assertEqual(self.alpha.memberships.count(), 1)
        self.alpha_membership.refresh_from_db()
        self.assertEqual(self.alpha_membership.role, Role.MANAGER)

    # 4. Changing Beta's role must leave Alpha's role unchanged.
    def test_roles_are_independent(self):
        beta_membership = OrganizationMembership.objects.create(
            user=self.user, organization=self.beta, role=Role.VIEWER
        )
        beta_membership.role = Role.EDITOR
        beta_membership.save(update_fields=["role"])
        beta_membership.refresh_from_db()
        self.alpha_membership.refresh_from_db()
        self.assertEqual(beta_membership.role, Role.EDITOR)
        self.assertEqual(self.alpha_membership.role, Role.MANAGER)

    # 5. Omitting the role gives the least privileged role.
    def test_default_role_is_viewer(self):
        membership = OrganizationMembership.objects.create(
            user=self.user, organization=self.beta
        )
        membership.refresh_from_db()
        self.assertEqual(membership.role, Role.VIEWER)

    # 6. Choices are checked by Django's model validation.
    def test_model_validation_rejects_unknown_role(self):
        membership = OrganizationMembership(
            user=self.user, organization=self.beta, role="unknown"
        )
        with self.assertRaises(ValidationError) as error:
            membership.full_clean()
        self.assertEqual(error.exception.error_dict["role"][0].code, "invalid_choice")

    # 7. PROTECT prevents deleting an organization with members.
    def test_organization_with_members_is_protected(self):
        with self.assertRaises(ProtectedError):
            self.alpha.delete()
        self.assertTrue(self.user.organization_memberships.exists())

    # 8. CASCADE removes a deleted user's memberships only.
    def test_user_deletion_preserves_other_members(self):
        OrganizationMembership.objects.create(user=self.user, organization=self.beta)
        other = OrganizationMembership.objects.create(
            user=self.other_user, organization=self.alpha
        )
        user_id = self.user.pk
        self.user.delete()
        self.assertFalse(
            OrganizationMembership.objects.filter(user_id=user_id).exists()
        )
        self.assertTrue(self.alpha.memberships.filter(pk=other.pk).exists())
        self.assertTrue(Organization.objects.filter(pk=self.beta.pk).exists())


# 2.6.7.2 Test scenarios
# I executed all eight new tests successfully.
# ID	Test scenario	Expected result	Status
# 01	User joins two organizations	Allowed	✅
# 02	Organization has multiple users	Allowed	✅
# 03	Duplicate membership	IntegrityError	✅
# 04	Change role in Beta	Alpha role unchanged	✅
# 05	Create membership without role	Viewer	✅
# 06	Validate unknown role	ValidationError	✅
# 07	Delete organization with members	ProtectedError	✅
# 08	Delete user	Remove their memberships only	✅
