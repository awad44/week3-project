from django.contrib import admin

from .models import Organization, OrganizationMembership, Task


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("id", "name")
    search_fields = ("name",)


@admin.register(OrganizationMembership)
class OrganizationMembershipAdmin(admin.ModelAdmin):

    # Columns displayed in the membership table.
    list_display = (
        "id",
        "user",
        "organization",
        "role",
    )

    # Filter memberships by organization and role.
    list_filter = (
        "organization",
        "role",
    )

    # Search for memberships.
    search_fields = (
        "user__username",
        "user__email",
        "organization__name",
    )

    # Searchable dropdowns when creating memberships.
    # Instead of loading thousands of users into a dropdown, administrators can search by typing a name.
    autocomplete_fields = (
        "user",
        "organization",
    )

    # Reduce database queries.
    # Retrieves related users and organizations together with memberships, reducing additional database queries.
    list_select_related = (
        "user",
        "organization",
    )

    # Default sorting.
    ordering = (
        "organization__name",
        "user__username",
    )

    # Display 20 memberships per page.
    list_per_page = 20

    # Prevent accidental reassignment of memberships.
    def get_readonly_fields(self, request, obj=None):
        if obj is not None:
            return ("user", "organization")

        return ()


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "title",
        "completed",
        "owner",
        "project",
        "organization",
    )
    list_filter = ("completed", "organization")
    search_fields = ("title",)
