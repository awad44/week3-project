from django.db import IntegrityError, transaction
from django.db.models import Count
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)
from rest_framework import status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from tasks.pagination import TaskPageNumberPagination
from tasks.schema import OrganizationSchema
from tasks.tenancy import get_active_membership

from .filters import ProjectFilter
from .models import Project, ProjectCreateIdempotency
from .permissions import ProjectRBACPermission
from .serializers import ProjectSerializer, ProjectV2Serializer


# CRUD routes provided by ModelViewSet under /api/, /api/v1/ and /api/v2/.
# GET    /projects/      -> list()
# GET    /projects/{id}/ -> retrieve()
# POST   /projects/      -> create()
# PUT    /projects/{id}/ -> update()
# PATCH  /projects/{id}/ -> partial_update()
# DELETE /projects/{id}/ -> destroy()
@extend_schema_view(
    list=extend_schema(
        summary="List projects",
        description=(
            "All members can list projects in the active organization. Supports "
            "filtering, search, ordering and pagination."
        ),
        tags=["Projects"],
    ),
    retrieve=extend_schema(
        summary="Retrieve a project",
        description=(
            "All members can read a project in the active organization. Records "
            "outside it return 404."
        ),
        tags=["Projects"],
    ),
    create=extend_schema(
        summary="Create a project",
        description=(
            "Editors and managers can create a project in the active organization. "
            "The server assigns the creator. An Idempotency-Key is scoped to the "
            "user, organization and resource. Repeat the same data and API version "
            "to replay the original response."
        ),
        tags=["Projects"],
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=False,
                description=(
                    "Unique key of 8 to 128 characters. Reuse it when retrying "
                    "the same project creation request."
                ),
            )
        ],
    ),
    update=extend_schema(
        summary="Replace a project",
        description=(
            "Replace editable fields. Editors may update projects they created. "
            "Managers may update any project in the active organization."
        ),
        tags=["Projects"],
    ),
    partial_update=extend_schema(
        summary="Partially update a project",
        description=(
            "Update only the submitted fields. Editors may update projects they "
            "created. Managers may update any project in the active organization."
        ),
        tags=["Projects"],
    ),
    destroy=extend_schema(
        summary="Delete a project",
        description=(
            "Only managers can delete empty projects in the active organization. A "
            "project with tasks returns 400."
        ),
        tags=["Projects"],
    ),
)
class ProjectViewSet(viewsets.ModelViewSet):
    schema = OrganizationSchema()
    queryset = Project.objects.none()
    throttle_scope = "projects"
    serializer_class = ProjectSerializer
    authentication_classes = (JWTAuthentication, SessionAuthentication)
    permission_classes = (IsAuthenticated, ProjectRBACPermission)
    pagination_class = TaskPageNumberPagination
    filter_backends = (SearchFilter, OrderingFilter, DjangoFilterBackend)
    search_fields = ("name", "description")
    ordering_fields = ("id", "name", "created_at")
    ordering = ("id",)
    filterset_class = ProjectFilter

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Project.objects.none()

        organization_id = get_active_membership(self.request).organization_id

        return (
            Project.objects.filter(organization_id=organization_id)
            .annotate(task_count=Count("tasks"))
            .select_related("organization", "created_by")
            .order_by("id")
        )

    # POST create() accepts an optional Idempotency-Key for safe retries.
    def create(self, request, *args, **kwargs):
        # Resolve the same organization for normal creation and retries.
        organization_id = get_active_membership(request).organization_id
        key = request.headers.get("Idempotency-Key")

        if key is None:
            return super().create(request, *args, **kwargs)

        key = key.strip()
        if not 8 <= len(key) <= 128:
            raise ValidationError(
                {"Idempotency-Key": ["Key must contain 8 to 128 characters."]}
            )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Store the logical content of the request.
        payload = {
            "api_version": request.version or "v1",
            "name": serializer.validated_data["name"],
            "description": serializer.validated_data.get("description", ""),
        }
        lookup = {
            "user": request.user,
            "organization_id": organization_id,
            "key": key,
        }

        try:
            with transaction.atomic():
                record = ProjectCreateIdempotency.objects.create(
                    **lookup,
                    request_payload=payload,
                    response_payload={},
                )
                self.perform_create(serializer)
                result = dict(serializer.data)
                record.response_payload = result
                record.save(update_fields=["response_payload"])
        except IntegrityError:
            record = ProjectCreateIdempotency.objects.filter(**lookup).first()
            if record is None:
                raise

            if record.request_payload != payload:
                return Response(
                    {
                        "error": {
                            "code": "idempotency_conflict",
                            "message": (
                                "This key was already used with different "
                                "project data."
                            ),
                            "details": None,
                        }
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            # Same key, same request: return saved response.
            return Response(
                record.response_payload,
                status=status.HTTP_201_CREATED,
                headers={"Idempotency-Replayed": "true"},
            )
        # first successful request: return the new project.
        return Response(
            result,
            status=status.HTTP_201_CREATED,
            headers={"Idempotency-Replayed": "false"},
        )

    # Assigns trusted server-side ownership and organization.
    # POST create() calls this hook to set the organization and creator.
    def perform_create(self, serializer):
        serializer.save(
            organization_id=get_active_membership(self.request).organization_id,
            created_by=self.request.user,
        )

    # DELETE destroy() calls this hook; block deletion when tasks exist.
    def perform_destroy(self, instance):
        if instance.tasks.exists():
            raise ValidationError(
                {"project": ["Cannot delete a project that contains tasks."]}
            )

        instance.delete()

    # API versioning: return a different serializer for v2, which adds task_count.
    def get_serializer_class(self):
        if self.request.version == "v2":
            return ProjectV2Serializer

        return ProjectSerializer
