# Secure backend playbook for Django REST Framework

Use this document when starting another multi-tenant API. Copy the decision record and acceptance matrix into your new repository. Replace the examples with your own data model, roles and limits. The source links point to the [Week 3 implementation](../README.md). The deployment checklist describes additional work for a live service.

## 1. Decision record for a new resource

Fill in one copy for each resource before writing its viewset. Keep the answers next to the API contract.

```text
Resource and route:
Sensitive fields and data retention:
Tenant source and membership rule:
Allowed actions by role:
Ownership and state restrictions:
Writable fields / server-assigned fields:
Related IDs and allowed queryset for each:
Create, PUT and PATCH invariants:
Database constraints / deletion behavior:
Retry scope, payload, expiry and replay policy:
Filters, ordering, page cap and request limits:
Public errors / private audit events:
Version, schema link and compatibility promise:
Positive test / wrong role / other tenant / replay:
Release owner, migration plan and rollback:
```

**Worked example — Task.** An editor in Alpha creates a task using an Alpha project ID. The server assigns the editor and Alpha. The editor may edit it while pending. A manager in Alpha can edit it after completion. Nobody in Beta can retrieve it through the task API. Sending a Beta project ID on PATCH must fail and leave the original project unchanged.

## 2. Implementation map

| Control | Week 3 reference | Rule to carry forward |
| --- | --- | --- |
| Identity | [JWT and session routes](../config/urls.py), [settings](../config/settings.py) | Decide which endpoints allow anonymous access. Require authentication everywhere else. Verify credentials separately from role and tenant checks. |
| Membership | [OrganizationMembership](../tasks/models.py) | A user with no valid membership gets no tenant data. The current one-to-one relationship permits at most one membership. |
| Roles and ownership | [Task permissions](../tasks/permissions.py), [project permissions](../projectapp/permissions.py) | Check the HTTP action, then the target object, organization, owner and current state. Deny unrecognized actions. |
| Reads and writes | [Task viewset](../tasks/views.py), [project viewset](../projectapp/views.py) | Scope the base queryset before list, detail, search, pagination or aggregation. Assign trusted fields on the server. |
| Request integrity | [Task serializer](../tasks/serializers.py), [project serializer](../projectapp/serializers.py) | Allowlist fields. Restrict writable related IDs to the same tenant. Validate the final state on partial updates. |
| Database integrity | [Task models](../tasks/models.py), [project models](../projectapp/models.py) | Require foreign keys, choose PROTECT or CASCADE deliberately and enforce uniqueness in PostgreSQL. |
| Safe retries | Both viewsets and their creation records | Use a transaction, unique key scope, validated request snapshot and saved response. Decide how long to retain them. |
| Errors | [Custom handler](../tasks/exceptions.py) | Keep HTTP status, stable error code, message and field details. Leave unexpected exceptions to server error handling. |
| Bounded queries | [Pagination](../tasks/pagination.py), [task filters](../tasks/filters.py), [project filters](../projectapp/filters.py) | Limit page size, search fields, sort fields and date lookups. Measure query count as page size grows. |
| Contract | [Routes](../config/urls.py), [v1](../schema-v1.yaml), [v2](../schema-v2.yaml) | Pin Swagger to the appropriate schema. Validate each version and compare documented fields with real responses. |
| Quality | [API suite](../tasks/tests.py), [hooks](../.pre-commit-config.yaml), [dependencies](../requirements.txt) | Test allow and deny paths with separate tenants. Review migrations and dependency updates. Run checks in CI as well as locally. |

## 3. Build the authorization boundary

1. **Authenticate.** Week 3 accepts JWT Bearer tokens or Django sessions. A valid token establishes identity. Check membership and permissions on each request. Preserve CSRF checks for session writes.
2. **Resolve the tenant.** Derive it from an authorized membership. If your product allows switching, require a selected organization, verify the user belongs to it and resolve the role from that membership. Enforce uniqueness on the user and organization pair. Never pick the first membership for a multi-organization account.
3. **Check the action.** Map GET, HEAD and OPTIONS to view, POST to add, PUT and PATCH to change, DELETE to delete. Use the current app label. In Week 3 that means `tasks.*_task` and `projectapp.*_project`.
4. **Scope the queryset.** List operations do not individually run object permissions. Start from a tenant filter and return an empty queryset without a tenant. Use the scoped lookup for detail actions. Apply the same rule to exports, counts, comments and background jobs.
5. **Check the object.** Require the same tenant before applying manager or owner rules. For a normal editor, check the stored owner and completion state before accepting updates. A client cannot grant itself ownership by adding a field.
6. **Check every related ID.** Start writable relationship fields with `objects.none()`. Populate the choices from the authorized organization in `get_fields()`. Check both POST and updates. A valid foreign key alone cannot prove that two rows share a tenant.
7. **Cover other write paths.** Admin operations, imports, jobs and seed scripts can bypass API serializers. Enforce equivalent invariants there. Review direct grants when moving a model between apps. The Week 3 migration copies group grants only.

### Which DRF method should change?

| Need | Extension point |
| --- | --- |
| Limit visible rows, including detail lookups | `get_queryset()` |
| Switch output by API version | `get_serializer_class()` |
| Restrict a submitted relationship | `get_fields()` or a scoped related field |
| Clean a field or validate combined state | `validate_<field>()` and `validate()` |
| Assign organization and creator | `perform_create(serializer)` |
| Save an updater or enforce a save-time rule on PUT and PATCH | `perform_update(serializer)` when needed |
| Prevent deletion when dependent rows exist | `perform_destroy(instance)` plus database protection |
| Change the HTTP response, replay a POST or handle a conflict | Override the corresponding `create()`, `update()` or `destroy()` action. Delegate ordinary requests to DRF. |

Week 3 overrides both create actions and the project deletion hook. Standard PUT and PATCH use DRF's update flow. During PATCH, combine supplied fields with the stored values before checking rules such as “completed tasks require a description.”

## 4. Authentication and retries

### Token lifecycle

- Week 3 issues 15-minute access tokens and 7-day refresh tokens. Rotation replaces the refresh token and blacklists the old one. Coordinate concurrent refresh attempts so a client does not reuse an old token.
- Logout blacklists the current refresh token. Clear client state. Decide whether the remaining access lifetime is acceptable for your product.
- Choose storage for the client. For browser cookies, use Secure, HttpOnly, appropriate SameSite settings and CSRF protection for unsafe requests. Browser cookie authentication needs server support. Week 3's JWT path reads a Bearer header.
- Keep passwords, bearer tokens, cookies and refresh bodies out of logs, exported API collections and screenshots. Plan cleanup of expired token records.

### Idempotent POST algorithm

1. Authenticate and authorize every attempt. If the header is absent, use normal creation.
2. Trim the key and check its length. Week 3 accepts 8–128 characters. Validate the body before reserving a key.
3. Build a normalized payload with defaults, API version and relevant relationship IDs. Ignore client-supplied ownership. Keep task and project key spaces separate.
4. In one transaction, insert a record unique by user, organization and key, create the resource, then store the response. A failed operation must roll back both writes.
5. On a uniqueness conflict, read the record **outside** the failed atomic block. If there is no matching record, propagate the database error. For a matching payload, replay the original **201** and ID. For a different valid payload, return **409**.
6. Before reusing this pattern, specify expiry, size limits, sensitive field removal and whether replay is allowed after resource deletion or permission changes. Week 3 stores JSON snapshots without an automatic expiry policy.

### Query and load controls

Week 3 uses page numbers (5 by default, 20 maximum), explicit order fields and inclusive timestamp filters. Project queries use `select_related` for the creator and organization and `Count("tasks")` for v2. An annotated zero is valid. Fall back to a count only when the annotation is absent. Profile task reads for extra queries on owner, organization and project.

The example rates are 5/minute anonymous, 8/minute per user and 5/minute per resource scope. Check the shared user budget before interpreting a scope test. Use a shared cache across workers and additional limits at the network boundary for a deployed service. Give login and refresh endpoints a separate abuse-control policy.

## Acceptance matrix

Use two organizations, two editors in the first organization, one viewer, one manager and a user without a membership. Include a pending task, a completed task, an empty project and a project with tasks. Run writes only against disposable data. Record the status, response and database state for each case. These are recommended checks, including cases outside the current automated suite.

| ID | Exercise | Evidence of success |
| --- | --- | --- |
| AUTH-01 | Request a protected list anonymously, then with an expired token, then a valid member token | 401, 401, 200. No private data in errors |
| AUTH-02 | Login, verify, rotate refresh, retry the old refresh, blacklist the new one and retry it | Valid token verifies. Both retired refresh tokens fail. Client discards its copies |
| AUTH-03 | Use session authentication for an unsafe request without and with CSRF protection | First request denied, authorized request with CSRF succeeds |
| RBAC-01 | As a viewer, read and attempt writes. Repeat with no membership | Viewer reads only. Missing membership denies all resource access |
| RBAC-02 | Editor edits own pending task, completed task, another owner's task and another creator's project | Only the first update succeeds. Denied rows are unchanged |
| RBAC-03 | Manager with only current app permissions deletes an empty project and attempts a populated one | 204 then 400. Populated project and child tasks remain |
| TEN-01 | Query another tenant via list, search, filters, pagination, detail, edit and delete with an otherwise authorized user | No leaked rows or counts. Out-of-scope item lookups return 404. No mutation |
| TEN-02 | Submit another tenant's project ID on task POST, PUT and PATCH | 400 on all three. No new task, original relationship preserved |
| TEN-03 | Submit fake owner, creator or organization IDs | Server identity wins or input is rejected. Verify by rereading the record |
| VAL-01 | Test trimmed names and titles of length 2, 3, 200 and 201, descriptions of 1,000 and 1,001 characters, null or omitted project on create | Boundary values pass. Invalid values give field errors without database exceptions |
| VAL-02 | PATCH only completed to true on a task with an empty description. Repeat with a valid description | 400 then 200 for an authorized editor. Omitted fields survive |
| CRUD-01 | For both resources create, retrieve, replace, patch, delete, then retrieve again as manager | 201, 200, 200, 200, 204, 404. Remove disposable tasks before their project |
| RETRY-01 | On each resource send the same keyed request twice, then change the body or version | One row, same ID, replay false then true, conflict 409 for changed valid input |
| RETRY-02 | Send concurrent identical requests, reuse the key as a different user, try invalid body then corrected body | One commit per scope. No response crosses users. Validation failure does not consume a fresh key |
| LIST-01 | Filter by exact UTC boundary, invalid date, substring and completion. Sort both ways and request page size 100 | Inclusive timestamps, 400 for invalid date, correct order and at most 20 rows |
| VER-01 | Check both schemas and GET the same list and detail records under v1, v2 and the alias | Only explicit v2 returns correct title length and task count, including zero |
| RATE-01 | In separate fresh windows, issue six rapid reads per scope. Then mix five task and four project requests in a fresh window | Sixth scoped request and ninth mixed request return 429. Access recovers after reset |
| ERR-01 | Review malformed requests and denied responses | Stable error shape. No secrets, stack traces or foreign object details |
| DB-01 | Migrate an empty database and an upgrade copy with preexisting data | Tables, IDs, links and expected grants survive. Check moved model permissions at both request and object level |

## Deployment checklist

**Production work for a new project.** The Week 3 repository is a development example. Its committed Django key must be treated as public. Anyone reusing it as a signing secret would put tokens at risk. Replace it before deployment and rotate any deployed keys that used it. The sample below belongs in a new project's production settings. It is not active in Week 3.

```python
import os

from django.core.exceptions import ImproperlyConfigured

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = [
    host.strip() for host in os.environ["DJANGO_ALLOWED_HOSTS"].split(",")
    if host.strip()
]
if not SECRET_KEY.strip() or not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Set a secret key and explicit production hosts.")

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
```

Use independent, randomly generated secrets per environment. For a separate JWT signing key, set `SIGNING_KEY` in the existing `SIMPLE_JWT` dictionary from a secret manager. Plan how clients reauthenticate after rotation. Configure trusted proxy HTTPS detection before enabling redirects behind a proxy.

- [ ] **Secrets and access** — keep secrets outside Git and build logs. Use a restricted database role. Separate migration privileges. Restrict admin and documentation exposure.
- [ ] **Transport and clients** — enforce HTTPS, verify host and proxy handling, allow only intended browser origins and retain CSRF defenses. Introduce HSTS after validating HTTPS for the intended hosts.
- [ ] **Data and recovery** — validate file types and sizes if uploads are enabled. Bound payload sizes, timeouts and replay storage. Back up data, test restoration and review destructive cascades.
- [ ] **Monitoring** — capture request ID, actor ID, tenant ID, action, result and latency. Redact tokens and sensitive bodies. Alert on unusual authorization denials, repeated login failures, 429s and 5xx errors.
- [ ] **Release** — review dependency advisories and pinned versions. Run tests against PostgreSQL, verify schema diffs, run `python manage.py check --deploy` with production settings, document rollback and use a production WSGI or ASGI server.

## Pull request template

```markdown
### Change and risk
- Resource, route and version:
- Users and organizations affected:
- Data or permissions changed:

### Evidence
- [ ] Authorized and denied cases verified
- [ ] Second tenant tested for reads, writes and related IDs
- [ ] Validation, retries and throttling checked where relevant
- [ ] Migrations reviewed on clean and upgraded data
- [ ] Schemas, examples and client compatibility reviewed
- [ ] No credentials or real user payloads in evidence

### Delivery
- Commands and results:
- Remaining limitations and owner:
- Rollback procedure:
```

## Further reading

- [Django deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/)
- [DRF permissions](https://www.django-rest-framework.org/api-guide/permissions/) and [throttling](https://www.django-rest-framework.org/api-guide/throttling/)
- [Simple JWT settings](https://django-rest-framework-simplejwt.readthedocs.io/en/latest/settings.html) and [token blacklist](https://django-rest-framework-simplejwt.readthedocs.io/en/latest/blacklist_app.html)
- [drf-spectacular versioned schemas](https://drf-spectacular.readthedocs.io/en/stable/faq.html)
- [OWASP REST Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html)
