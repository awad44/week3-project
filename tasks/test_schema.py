"""Check the client contract for both live OpenAPI versions."""

from django.test import SimpleTestCase
from drf_spectacular.generators import SchemaGenerator

from .tenancy import ORGANIZATION_HEADER


class OrganizationSchemaTests(SimpleTestCase):
    def test_organization_header_and_responses(self):
        for version in ("v1", "v2"):
            paths = SchemaGenerator(api_version=version).get_schema(public=True)[
                "paths"
            ]
            for prefix in ("/api/", f"/api/{version}/"):
                for resource in ("tasks", "projects"):
                    collection = f"{prefix}{resource}/"
                    for path, methods in (
                        (collection, ("get", "post")),
                        (collection + "{id}/", ("get", "put", "patch", "delete")),
                    ):
                        for method in methods:
                            with self.subTest(
                                version=version, path=path, method=method
                            ):
                                operation = paths[path][method]
                                headers = [
                                    p["name"]
                                    for p in operation.get("parameters", [])
                                    if p["in"] == "header"
                                ]
                                self.assertEqual(headers.count(ORGANIZATION_HEADER), 1)
                                responses = operation["responses"]
                                self.assertTrue(
                                    {"400", "401", "403", "429"} <= responses.keys()
                                )
                                if method == "post":
                                    self.assertIn("Idempotency-Key", headers)
                                    self.assertIn(
                                        "Idempotency-Replayed",
                                        responses["201"]["headers"],
                                    )
                                    self.assertIn("409", responses)
                                if path != collection:
                                    self.assertIn("404", responses)
                                if method == "delete":
                                    self.assertNotIn("content", responses["204"])
                                elif method == "get":
                                    schema = responses["200"]["content"][
                                        "application/json"
                                    ]["schema"]
                                    self.assertEqual(
                                        "V2" in schema["$ref"], prefix == "/api/v2/"
                                    )
            for path, methods in paths.items():
                if path.startswith("/api/auth/"):
                    for operation in methods.values():
                        for param in operation.get("parameters", []):
                            self.assertNotEqual(param["name"], ORGANIZATION_HEADER)
