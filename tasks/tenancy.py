"""Resolve the authenticated user's organization for one API request."""

import re

from rest_framework.exceptions import (
    NotAuthenticated,
    PermissionDenied,
    ValidationError,
)
from rest_framework.request import Request

from .models import OrganizationMembership

ORGANIZATION_HEADER = "X-Organization-ID"
# Organization uses a PostgreSQL bigint primary key.
MAX_ORGANIZATION_ID = 2**63 - 1


def _parse_organization_id(value: str) -> int:
    # Reject blank, signed, repeated and oversized values before querying.
    if re.fullmatch(r"[0-9]{1,19}", value):
        organization_id = int(value)
        if 1 <= organization_id <= MAX_ORGANIZATION_ID:
            return organization_id

    raise ValidationError(
        {ORGANIZATION_HEADER: ["Provide a positive integer organization ID."]}
    )


# Resolves and validates the selected organization.
def get_active_membership(request: Request) -> OrganizationMembership:
    """Return one verified membership, requiring a selection if several exist."""
    user = request.user
    if not user.is_authenticated or not user.is_active or user.pk is None:
        raise NotAuthenticated()

    header = request.headers.get(ORGANIZATION_HEADER)
    cache_key = (user.pk, header)
    cached = getattr(request, "_active_membership_cache", None)
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    # A header selects an organization. Only the user's membership grants access.
    memberships = OrganizationMembership.objects.filter(user_id=user.pk)
    if header is not None:
        memberships = memberships.filter(organization_id=_parse_organization_id(header))

    # Two rows are enough to distinguish a single membership from multiple ones.
    matches = list(memberships.select_related("organization")[:2])
    if not matches:
        raise PermissionDenied("You do not have access to this organization.")
    if len(matches) > 1:
        raise ValidationError(
            {ORGANIZATION_HEADER: ["Select an organization using X-Organization-ID."]}
        )

    membership = matches[0]
    request._active_membership_cache = (cache_key, membership)
    return membership


# The new tenancy.py will provide one shared function.
# get_active_membership(request)
# Its responsibilities will include:
# •	Reading the organization header.
# •	Validating the organization ID.
# •	Verifying membership.
# •	Returning the active membership and role.
# •	Caching the result for the current request.
