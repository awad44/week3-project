Project & Task Management API

**NERUOS Full-Stack Engineering Internship · Weeks 3–4**

A Django REST Framework API for teams that share projects and tasks within an organization. The server assigns ownership and checks the selected organization against the signed-in user’s memberships. An editor can update their own pending task, but cannot move it into another organization's project.

[Local setup](#local-setup) · [First request](#first-request) · [API reference](#api-reference) · [Access rules](#access-rules) · [Delivery checks](#delivery-checks) · [Reusable backend guide](docs/secure-backend.md)

| Version | Local Swagger UI | Live OpenAPI | Saved schema | Response fields |
| --- | --- | --- | --- | --- |
| v1 | [Open v1](http://127.0.0.1:8000/api/docs/) | [Schema](http://127.0.0.1:8000/api/schema/v1/) | [YAML](schema-v1.yaml) | Base project and task fields |
| v2 | [Open v2](http://127.0.0.1:8000/api/docs/v2/) | [Schema](http://127.0.0.1:8000/api/schema/v2/) | [YAML](schema-v2.yaml) | Adds project `task_count` and task `title_length` |

Use the explicit `/api/v2/` operations in Swagger v2. The unversioned `/api/projects/` and `/api/tasks/` aliases default to v1, even when shown on the v2 page.

## Local setup

Use Python 3.11, PostgreSQL and PowerShell. Run commands from the directory containing `manage.py`. [requirements.txt](requirements.txt) pins Django, DRF, psycopg, Simple JWT, django-filter, drf-spectacular and the development tools.

### 1. Install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
pre-commit install
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

### 2. Configure PostgreSQL

Create a local database owned by your development role using pgAdmin or PostgreSQL's command line. Set these values in the ignored `.env` file.

| Variable | Value |
| --- | --- |
| `DB_NAME` | Name of the database you created, e.g. `week3project_api` |
| `DB_USER`, `DB_PASSWORD` | Local PostgreSQL role and password |
| `DB_HOST`, `DB_PORT` | Defaults are `localhost` and `5432` |

Set a unique local `SECRET_KEY`, `DEBUG` and `ALLOWED_HOSTS` in `.env`. Keep secrets out of Git. See the [deployment checklist](docs/secure-backend.md#deployment-checklist).

### 3. Initialize and start

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

In [Django Admin](http://127.0.0.1:8000/admin/), create an organization and an ordinary user. Link them with an **Organization membership** and select **Editor** for the walkthrough. Use a separate browser session for API testing.

## Access rules

Each user can have one membership per organization. The selected membership determines API access, including for staff and superusers. Global Django groups do not grant task or project API permissions.

| Membership role | Actions in the selected organization |
| --- | --- |
| Viewer | Read tasks and projects |
| Editor | Also create both, edit their own pending tasks and edit projects they created |
| Manager | Also edit any task or project, delete tasks and delete empty projects |

### Switch organizations in Swagger

1. Find the **organization IDs** in Django Admin. For example, a user could be Manager in Alpha (ID 1) and Viewer in Beta (ID 2).
2. After signing in, open **GET /api/v2/tasks/** in [Swagger v2](http://127.0.0.1:8000/api/docs/v2/), select **Try it out**, enter `1` in `X-Organization-ID` and execute. Change it to `2` and execute with the same access token. Each response contains only the selected organization's tasks.
3. Send the header on each task and project request. It is optional with one membership and required with several. A malformed ID or missing required selection returns **400**. An unknown organization or missing membership returns **403**.
4. With Beta selected, a write as Viewer returns **403**. A lookup of an Alpha task returns **404**. When creating a task as an Editor or Manager, choose a project in the same organization. A project from another membership returns **400**.

## First request

1. Open [Swagger v2](http://127.0.0.1:8000/api/docs/v2/). Under **Authentication**, run **GET /api/auth/csrf/** to initialize the CSRF cookie. Use the same browser and hostname throughout.
2. Run **POST /api/auth/login/** with the editor's `username` and `password`. Swagger sends the CSRF header on same-origin requests. Copy only `access` into **Authorize**. Swagger adds the Bearer prefix. Other HTTP clients should send `Authorization: Bearer <access-token>`.
3. For the remaining steps, use the same editor organization in `X-Organization-ID` on each request. Send **POST /api/v2/projects/** with the following JSON. Expect **201**, a new `id` and `task_count: 0`.

```json
{
  "name": "Website launch",
  "description": "Prepare the public site for release."
}
```

4. Send **POST /api/v2/tasks/**. Replace `42` with the project ID from step 3. Use a fresh `Idempotency-Key` such as `launch-check-001` in the header field.

```json
{
  "title": "Review homepage",
  "description": "Check the navigation and contact links.",
  "completed": false,
  "project": 42
}
```

5. Expect **201** and `title_length: 15`. Repeat with the same key and body. The ID stays the same and `Idempotency-Replayed` becomes `true`. Retrieve the project with **GET /api/v2/projects/{id}/**. Its count should be **1**.

### Authentication lifecycle

For browser requests, use `credentials: "include"` on all four calls. For local development, pair `localhost:5173` with `localhost:8000`, or use `127.0.0.1` for both.

| Method | Route | What to send | Expected result |
| --- | --- | --- | --- |
| GET | `/api/auth/csrf/` | No credentials required | **200** sets the CSRF cookie and returns `csrfToken` |
| POST | `/api/auth/login/` | `username` and `password` as JSON | **200** returns `access` and a new `csrfToken`, and sets the HttpOnly refresh cookie |
| POST | `/api/auth/refresh/` | Refresh cookie, empty body | **200** returns a new `access`, replaces the refresh cookie and blacklists the previous refresh token |
| POST | `/api/auth/logout/` | Refresh cookie if present, empty body | **204** revokes the current valid refresh token and clears the cookie. Repeated logout also returns **204** |

**CSRF protection.** Send the CSRF cookie and the latest `csrfToken` in the `X-CSRFToken` header on every POST above. Login rotates the CSRF secret, so replace the initial token with the one returned by login. In Swagger, reload the docs after login to pick up the new CSRF secret before testing refresh or logout.

**Token storage.** Keep the 15-minute access token in React memory. The browser manages the 7-day HttpOnly refresh cookie under `/api/auth/`. Authentication responses use `Cache-Control: no-store`.

**Logout.** Clear the access token from memory or select **Logout** in Swagger's **Authorize** dialog after calling the logout endpoint. An issued access token can remain valid until it expires. Other devices stay signed in.

The browsable API also supports Django sessions via `/api-auth/login/`. Session writes require CSRF protection.

## API reference

Use `v1` or `v2` for `{version}`. Keep the trailing slash.

| Resource | Collection · GET list, POST create | Detail · GET, PUT, PATCH, DELETE |
| --- | --- | --- |
| Projects | `/api/{version}/projects/` | `/api/{version}/projects/{id}/` |
| Tasks | `/api/{version}/tasks/` | `/api/{version}/tasks/{id}/` |

GET and successful updates return **200**. POST returns **201**. DELETE returns **204** with no body. PUT requires the required writable fields. PATCH updates selected fields.

### Inputs and validation
### Current user

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/me/` | Retrieve authenticated user and memberships |
| GET | `/api/v2/me/` | Retrieve authenticated user and memberships |

Requires a valid JWT access token.

The endpoint returns the authenticated user's ID, username,
organization memberships and organization-specific roles.

- No organization selection is required.
- Users without memberships receive an empty list.
- Membership changes appear on the next request.
- Responses include `Cache-Control: no-store`.
- Anonymous requests return HTTP 401.
- Write operations return HTTP 405 for authenticated users.

The React frontend uses this endpoint after authentication
to initialize the user profile and organization selector.

- Projects require a trimmed `name` of 3–200 characters. Tasks require a trimmed `title` of 3–200 characters and a non-null `project` ID from the same organization.
- Both descriptions allow up to 1,000 characters. A completed task needs a nonblank description, including when a PATCH changes only `completed`.
- The server assigns organization and creator or owner. IDs, timestamps, related display names and v2 computed fields are read-only.

### Lists

Page numbering starts at 1. The default is 5 records, with a maximum `page_size` of 20. Responses contain `count`, `next`, `previous` and `results`.

| Resource | Filters | Search fields | Allowed ordering |
| --- | --- | --- | --- |
| Projects | `name_contains` | Name, description | `id`, `name`, `created_at` |
| Tasks | `title_contains`, `completed` | Title, description | `id`, `title`, `completed`, `created_at` |

Both support inclusive `created_after` and `created_before` timestamps. Default ordering is ascending ID. Prefix a field with `-` for descending order.

```http
GET /api/v2/projects/?name_contains=website&ordering=-created_at
GET /api/v2/tasks/?completed=false&search=homepage&page=1&page_size=5
GET /api/v1/tasks/?created_after=2026-10-01T00:00:00Z&created_before=2026-10-31T23:59:59Z
```

### Retries and rate limits

Both create endpoints accept an optional `Idempotency-Key` of 8–128 characters after trimming. Use one key per logical creation. Without a key, repeating a POST can create duplicates. A different user, organization or resource can reuse a key independently. The API checks current permissions before serving a replay.

| Request | Response |
| --- | --- |
| First valid keyed POST | **201**, `Idempotency-Replayed: false` |
| Same user, organization, resource, key, version and validated data | **201**, original response, `Idempotency-Replayed: true` |
| Same key in that scope with different valid data or API version | **409**, `idempotency_conflict` |

The configured rates are 5 requests/minute for anonymous clients, 8/minute per authenticated user and 5/minute each for the tasks and projects scopes. User and scope limits overlap. On **429**, respect `Retry-After` when present.

### Error responses

DRF errors use the [custom exception handler](tasks/exceptions.py). For example, an invalid task title returns **400**.

```json
{
  "error": {
    "code": "validation_error",
    "message": "Validation failed.",
    "details": {"title": ["Title must contain at least 3 characters."]}
  }
}
```

| Status | Meaning |
| --- | --- |
| 400 | Missing required organization selection, invalid input, inaccessible project assignment or nonempty project deletion |
| 401 | Missing or invalid credentials |
| 403 | Missing membership, permission or ownership |
| 404 | Record missing or outside the caller's organization for an authorized reader |
| 405 | HTTP method unavailable |
| 409 | Idempotency key conflict |
| 429 | Request limit reached |

## Architecture

| Module | Responsibilities |
| --- | --- |
| [config](config/urls.py) | Routing, JWT, versioned schemas and Swagger UI |
| [tasks](tasks/models.py) | Organization, OrganizationMembership, Task, Comment and TaskCreateIdempotency |
| [projectapp](projectapp/models.py) | Project and ProjectCreateIdempotency |
| Django auth | Users, groups and model permissions |

A membership links a Django user to one organization. Each project has a creator and belongs to an organization. Each task has an owner, organization and required project. Comments belong to a task and have an author. Deleting a task cascades to its comments. Comments have no standalone API in Week 3.

The project model moved into `projectapp` while retaining the existing `tasks_project` table. State-only migration operations preserve rows and foreign keys. A [data migration](projectapp/migrations/0002_transfer_project_permissions.py) copies existing group grants to the new app label.

Both [task](tasks/views.py) and [project](projectapp/views.py) viewsets scope `get_queryset()` by membership. They override `create()` for replay and conflict responses and `perform_create()` for trusted ownership. Project `perform_destroy()` blocks deletion while tasks exist. DRF handles standard updates through the permission and serializer checks.

The [membership resolver](tasks/tenancy.py) caches the verified selection only for the current request. A role change or revoked membership takes effect on the next request.

## Delivery checks

Run from the activated environment. Django's test runner creates a separate PostgreSQL database, so use a development role with permission to create the test database.

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate --check
python manage.py test -v 2
pre-commit run --all-files
```

[API tests](tasks/tests.py) exercise permissions, ownership, validation, cross-organization reads and assignments, retries, filtering, v2 project counts and throttling. See the [reusable acceptance matrix](docs/secure-backend.md#acceptance-matrix) for additional checks, including real JWT flows. If a hook reformats a file, review and stage it again before committing.

Regenerate the checked-in schemas whenever the API contract changes.

```powershell
python manage.py spectacular --api-version v1 --validate --file schema-v1.yaml
python manage.py spectacular --api-version v2 --validate --file schema-v2.yaml
```

### Optional demo data

[The seed script](seed_ai_detection_tasks.py) expects exactly one project named `AI-Cheating Detection` in `Beta`. Its creator must belong to Beta. It creates up to 15 pending tasks using project and title as lookup fields. Repeated runs skip matching rows.

```powershell
python manage.py shell -c "exec(open('seed_ai_detection_tasks.py', encoding='utf-8').read())"
```