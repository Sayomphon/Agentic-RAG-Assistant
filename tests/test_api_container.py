"""Static deployment-contract tests for the Phase 3 API container."""

from __future__ import annotations

import unittest
from pathlib import Path


class ApiContainerTests(unittest.TestCase):
    """Pin non-root, secret-free and localhost-safe container configuration."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
        cls.compose = Path("docker-compose.yml").read_text(encoding="utf-8")
        cls.production_compose = Path(
            "deploy/compose/docker-compose.production.yml"
        ).read_text(encoding="utf-8")
        cls.dockerignore = Path(".dockerignore").read_text(encoding="utf-8")
        cls.requirements = Path("requirements.txt").read_text(encoding="utf-8")

    def test_image_runs_as_non_root_with_healthcheck(self) -> None:
        self.assertIn("USER 10001:10001", self.dockerfile)
        self.assertIn("HEALTHCHECK", self.dockerfile)
        self.assertIn('"--factory"', self.dockerfile)
        self.assertNotIn("COPY .", self.dockerfile)

    def test_secrets_are_not_copied_into_image(self) -> None:
        self.assertIn(".env", self.dockerignore.splitlines())
        self.assertNotIn("OPENAI_API_KEY=", self.dockerfile)
        self.assertNotIn("COPY .env", self.dockerfile)

    def test_compose_binds_locally_and_drops_privileges(self) -> None:
        self.assertIn('"127.0.0.1:8000:8000"', self.compose)
        self.assertIn("read_only: true", self.compose)
        self.assertIn("no-new-privileges:true", self.compose)
        self.assertIn("cap_drop:", self.compose)
        self.assertIn("- ALL", self.compose)

    def test_compose_allows_the_internal_prometheus_scrape_host(self) -> None:
        self.assertIn(
            "API_TRUSTED_HOSTS: "
            "${API_TRUSTED_HOSTS:-localhost,127.0.0.1,testserver,api}",
            self.compose,
        )

    def test_language_runtime_uses_the_existing_writable_cache_boundary(self) -> None:
        self.assertIn("PYTHAINLP_DATA=/app/.cache/pythainlp", self.dockerfile)
        self.assertIn("PYTHAINLP_OFFLINE=1", self.dockerfile)
        self.assertIn("api_cache:/app/.cache", self.compose)

    def test_api_dependencies_are_directly_pinned(self) -> None:
        self.assertIn("fastapi==0.141.1", self.requirements)
        self.assertIn("uvicorn==0.52.2", self.requirements)
        self.assertIn("httpx==0.28.1", self.requirements)
        self.assertIn("httpx2==2.9.1", self.requirements)
        self.assertIn("gitpython==3.1.58", self.requirements)
        self.assertIn("pip==26.2 setuptools==83.0.0", self.dockerfile)

    def test_production_overlay_is_private_and_uses_mounted_api_secrets(self) -> None:
        self.assertGreaterEqual(self.production_compose.count("ports: !reset []"), 2)
        self.assertIn("internal: true", self.production_compose)
        self.assertIn(
            "OPENAI_API_KEY_FILE: /run/secrets/openai_api_key",
            self.production_compose,
        )
        self.assertIn(
            "QDRANT_API_KEY_FILE: /run/secrets/qdrant_api_key",
            self.production_compose,
        )
        self.assertNotIn("ENTERPRISE_POC_USER_ID", self.production_compose)
        self.assertIn("API_IDENTITY_MODE: oidc", self.production_compose)


if __name__ == "__main__":
    unittest.main()
