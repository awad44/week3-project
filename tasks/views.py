# after adding idempotency key #20
from django.db import IntegrityError, transaction
from django_filters.rest_framework import DjangoFilterBackend

# api documentation #21
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)
from rest_framework import status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import ValidationError
from rest_framework.filters import (
    OrderingFilter,
    SearchFilter,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import (
    JWTAuthentication,
)

from .filters import TaskFilter
from .models import Task, TaskCreateIdempotency
from .pagination import TaskPageNumberPagination
from .permissions import TaskRBACPermission
from .schema import OrganizationSchema
from .serializers import (
    TaskSerializer,
    TaskV2Serializer,
)
from .tenancy import get_active_membership


# CRUD routes provided by ModelViewSet under /api/, /api/v1/ and /api/v2/.
# GET    /tasks/      -> list()
# GET    /tasks/{id}/ -> retrieve()
# POST   /tasks/      -> create()
# PUT    /tasks/{id}/ -> update()
# PATCH  /tasks/{id}/ -> partial_update()
# DELETE /tasks/{id}/ -> destroy()
@extend_schema_view(
    list=extend_schema(
        summary="List tasks",
        description=(
            "All members can list tasks in the active organization. Supports "
            "filtering, search, ordering and pagination."
        ),
        tags=["Tasks"],
    ),
    retrieve=extend_schema(
        summary="Retrieve a task",
        description=(
            "All members can read a task in the active organization. Records outside "
            "it return 404."
        ),
        tags=["Tasks"],
    ),
    update=extend_schema(
        summary="Replace a task",
        description=(
            "Replace editable fields. Editors may update their own pending tasks. "
            "Managers may update any task. The project must belong to the active "
            "organization."
        ),
        tags=["Tasks"],
    ),
    partial_update=extend_schema(
        summary="Partially update a task",
        description=(
            "Update only the submitted fields. Editors may update their own pending "
            "tasks. Managers may update any task. The project must belong to the "
            "active organization."
        ),
        tags=["Tasks"],
    ),
    destroy=extend_schema(
        summary="Delete a task",
        description=("Only managers can delete tasks in the active organization."),
        tags=["Tasks"],
    ),
)
class TaskViewSet(viewsets.ModelViewSet):
    schema = OrganizationSchema()

    # Database records
    queryset = Task.objects.none()

    throttle_scope = "tasks"

    # Controls which records the user can access.
    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Task.objects.none()

        organization_id = get_active_membership(self.request).organization_id

        return Task.objects.filter(organization_id=organization_id).order_by("id")

    # Assigns trusted server-side ownership and organization.
    # POST create() calls this hook to set the organization and owner.
    def perform_create(self, serializer):
        serializer.save(
            organization_id=get_active_membership(self.request).organization_id,
            owner=self.request.user,
        )

    # after adding idempotency key #20
    # api Document the Idempotency-Key header
    @extend_schema(
        summary="Create a task",
        description=(
            "Editors and managers can create a task in the active organization. "
            "Select a project in that organization. The server assigns the owner. An "
            "Idempotency-Key is scoped to the user, organization and resource. "
            "Repeat the same data and API version to replay the original response."
        ),
        tags=["Tasks"],
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=False,
                description=(
                    "Unique key of 8 to 128 characters. "
                    "Reuse it when retrying the same task creation."
                ),
            )
        ],
    )
    # POST create() adds Idempotency-Key handling, then saves through perform_create().
    def create(self, request, *args, **kwargs):

        # Resolve the same organization for normal creation and retries.
        organization_id = get_active_membership(request).organization_id
        key = request.headers.get("Idempotency-Key")

        # Preserve normal POST behavior when no key is given.
        if key is None:
            return super().create(request, *args, **kwargs)

        key = key.strip()

        if not 8 <= len(key) <= 128:
            raise ValidationError(
                {"Idempotency-Key": ["Key must contain 8 to 128 characters."]}
            )

        # Validate the task using our existing serializer.
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Store the logical content of the request.
        payload = {
            "api_version": request.version or "v1",
            "title": serializer.validated_data["title"],
            "description": serializer.validated_data.get("description", ""),
            "completed": serializer.validated_data.get("completed", False),
            "project_id": (
                serializer.validated_data["project"].id
                if "project" in serializer.validated_data
                else None
            ),
        }

        lookup = {
            "user": request.user,
            "organization_id": organization_id,
            "key": key,
        }

        try:
            with transaction.atomic():

                record = TaskCreateIdempotency.objects.create(
                    **lookup,
                    request_payload=payload,
                    response_payload={},
                )
                # Your custom create() handles task idempotency. perform_create() runs inside the create flow
                # Uses our existing organization and owner logic.
                self.perform_create(serializer)

                result = dict(serializer.data)

                # Save the original successful response.
                record.response_payload = result
                record.save(update_fields=["response_payload"])

        except IntegrityError:

            # Another request already used this key.
            record = TaskCreateIdempotency.objects.filter(**lookup).first()

            if record is None:
                raise

            # Same key, different request: reject it.
            if record.request_payload != payload:
                return Response(
                    {
                        "error": {
                            "code": "idempotency_conflict",
                            "message": (
                                "This key was already used " "with different task data."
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

        # First successful request.
        return Response(
            result,
            status=status.HTTP_201_CREATED,
            headers={"Idempotency-Replayed": "false"},
        )

    # Default serializer
    serializer_class = TaskSerializer

    # This tells DRF to use session-based authentication for this ViewSet.
    authentication_classes = (JWTAuthentication, SessionAuthentication)

    # This tells DRF to deny access when the requester is not authenticated.
    permission_classes = (IsAuthenticated, TaskRBACPermission)

    # Pagination from #8
    pagination_class = TaskPageNumberPagination

    # Filtering, searching, and ordering
    filter_backends = (
        DjangoFilterBackend,
        SearchFilter,
        OrderingFilter,
    )

    # Filtering from #9
    filterset_class = TaskFilter

    # Searching from #9
    search_fields = (
        "title",
        "description",
    )

    # New: allowed ordering fields
    ordering_fields = (
        "id",
        "title",
        "completed",
        "created_at",
    )

    # New: default ordering
    ordering = ("id",)

    # API versioning from #7
    def get_serializer_class(self):
        if self.request.version == "v2":
            return TaskV2Serializer

        return TaskSerializer
