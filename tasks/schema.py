"""OpenAPI documentation shared by the task and project viewsets."""

from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse
from rest_framework import serializers

from .tenancy import MAX_ORGANIZATION_ID, ORGANIZATION_HEADER


class ErrorDetailSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField(allow_null=True)


class APIErrorSerializer(serializers.Serializer):
    error = ErrorDetailSerializer()


class OrganizationSchema(AutoSchema):
    """Document membership selection only on organization-scoped endpoints."""

    def get_operation(self, path, path_regex, path_prefix, method, registry):
        # Spectacular assigns the requested version to every mock request.
        # Unversioned aliases still use DRF's default version on the live API.
        if path.startswith(("/api/tasks/", "/api/projects/")):
            self.view.request.version = self.view.versioning_class.default_version
        return super().get_operation(path, path_regex, path_prefix, method, registry)

    def get_override_parameters(self):
        parameters = super().get_override_parameters() + [
            OpenApiParameter(
                name=ORGANIZATION_HEADER,
                location=OpenApiParameter.HEADER,
                type={
                    "type": "integer",
                    "format": "int64",
                    "minimum": 1,
                    "maximum": MAX_ORGANIZATION_ID,
                },
                required=False,
                description=(
                    "Required if you belong to multiple organizations. With one "
                    "membership you may omit this header. Enter your organization ID "
                    "on each request. Change the ID to switch roles and data using "
                    "the same access token."
                ),
            )
        ]
        if self.method == "POST":
            parameters.append(
                OpenApiParameter(
                    name="Idempotency-Replayed",
                    location=OpenApiParameter.HEADER,
                    type=bool,
                    response=[201],
                    description="For keyed requests, true means the original result was returned.",
                )
            )
        return parameters

    def get_response_serializers(self):
        # Preserve the versioned success serializer and list pagination.
        success = {"POST": 201, "DELETE": 204}.get(self.method, 200)
        responses = {
            success: None if success == 204 else super().get_response_serializers()
        }
        errors = {
            400: "Invalid input or X-Organization-ID, or multiple memberships without a selection.",
            401: "Authentication credentials are missing or invalid.",
            403: "No membership in the selected organization, insufficient role or ownership, or failed session CSRF check.",
            429: "Request limit reached. Respect Retry-After when present.",
        }
        if self.view.action == "list":
            errors[404] = "The requested page does not exist."
        elif self.view.action == "create":
            errors[409] = (
                "This key was already used for different data or a different API version in the same organization."
            )
        else:
            errors[404] = "Record not found in the active organization."
        for code, description in errors.items():
            responses[code] = OpenApiResponse(
                APIErrorSerializer, description=description
            )
        return responses
