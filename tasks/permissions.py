from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import OrganizationMembership
from .tenancy import get_active_membership

Role = OrganizationMembership.Role


class IsStaffOrReadOnly(BasePermission):
    message = "Only staff users can modify tasks."

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True

        return request.user.is_authenticated and request.user.is_staff


class MembershipPermission(BasePermission):
    """Shared rules for task and project endpoints."""

    # Determines whether the user can perform an action.
    # Question: Am I allowed to perform this type of operation?
    def has_permission(self, request, view):

        # Check authentication and retrieve the active role.
        role = get_active_membership(request).role

        # All recognized roles can read tasks and projects.
        if request.method in SAFE_METHODS:
            return role in Role.values

        # Editors and managers can create and update records.
        if request.method in ("POST", "PUT", "PATCH"):
            return role in (Role.EDITOR, Role.MANAGER)

        # Only managers can request deletion.
        if request.method == "DELETE":
            return role == Role.MANAGER

        # Deny unsupported methods.
        return False

    # Determines whether the user can act on a specific record.
    # Question: Am I allowed to perform this operation on this specific record?
    def has_object_permission(self, request, view, obj):

        # 1. Get the authenticated user's verified membership.
        membership = get_active_membership(request)

        # 2. Check organization / tenant isolation.
        # Even if the user belongs to both organizations.
        if obj.organization_id != membership.organization_id:
            return False

        # 3. Allow reading within the active organization.
        if request.method in SAFE_METHODS:
            return membership.role in Role.values

        # 4. Handle task and project updates.
        if request.method in ("PUT", "PATCH"):

            # Managers can update any record in their organization.
            if membership.role == Role.MANAGER:
                return True

            # Each app defines which records an editor can update.
            return membership.role == Role.EDITOR and self.can_editor_update(
                request, obj
            )

        # 5. Handle task and project deletion.
        # Only managers can delete records in their organization.
        return request.method == "DELETE" and membership.role == Role.MANAGER

    # Default behavior: deny editor updates.
    # Child classes override this method with their own rules.
    def can_editor_update(self, request, obj):
        return False


class TaskRBACPermission(MembershipPermission):
    message = "You do not have permission to perform this task action."

    # Override the parent method to apply task ownership rules.
    def can_editor_update(self, request, obj):

        # Check whether the authenticated user owns the task.
        # Editors can update only their own pending tasks.
        return obj.owner_id == request.user.pk and not obj.completed
        # The task permission class overrides it.
        # Application	Editor update condition
        # Tasks	Own task and incomplete
