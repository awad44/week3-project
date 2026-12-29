from tasks.permissions import MembershipPermission


class ProjectRBACPermission(MembershipPermission):
    message = "You do not have permission to perform this project action."

    # Override the parent method to apply project ownership rules.
    def can_editor_update(self, request, obj):

        # Check whether the authenticated user created the project.
        # Editors can update only their own projects.
        return obj.created_by_id == request.user.pk
        # Projects	Own project
