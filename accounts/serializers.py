from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from tasks.models import OrganizationMembership


# Returns organization information and role
class MembershipSerializer(serializers.ModelSerializer):

    # Return the organization name alongside its ID.
    organization_name = serializers.CharField(
        source="organization.name",
        read_only=True,
    )

    class Meta:
        model = OrganizationMembership
        fields = (
            "organization_id",
            "organization_name",
            "role",
        )


# 	Returns user information and their memberships
class CurrentUserSerializer(serializers.Serializer):

    # Return only the required user information.
    id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(read_only=True)

    memberships = serializers.SerializerMethodField()

    @extend_schema_field(MembershipSerializer(many=True))
    def get_memberships(self, obj):

        # Retrieve the user's memberships and organizations
        # together to avoid unnecessary database queries.
        memberships = obj.organization_memberships.select_related(
            "organization"
        ).order_by("organization_id")

        return MembershipSerializer(memberships, many=True).data
