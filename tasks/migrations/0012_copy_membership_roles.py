from django.db import migrations

ROLE_MAP = {
    "TaskViewers": "viewer",
    "TaskEditors": "editor",
    "TaskManagers": "manager",
}


def copy_membership_roles(apps, schema_editor):
    # Use the model and database for this migration.
    Membership = apps.get_model("tasks", "OrganizationMembership")
    db = schema_editor.connection.alias
    memberships = Membership.objects.using(db).select_related("user")

    for membership in memberships:
        user = membership.user
        if user.is_superuser:
            role = "manager"
        else:
            roles = [
                ROLE_MAP[name]
                for name in user.groups.using(db).values_list("name", flat=True)
                if name in ROLE_MAP
            ]
            # Avoid guessing when a user has no role or conflicting roles.
            if len(roles) != 1:
                raise RuntimeError(f"Review role groups for user {user.pk}")
            role = roles[0]

        membership.role = role
        membership.save(using=db, update_fields=["role"])


class Migration(migrations.Migration):
    dependencies = [
        ("tasks", "0011_support_multiple_organization_memberships"),
    ]

    operations = [
        migrations.RunPython(copy_membership_roles, migrations.RunPython.noop),
    ]
