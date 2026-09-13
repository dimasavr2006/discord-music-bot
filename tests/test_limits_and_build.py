import unittest
from pathlib import Path

from utils.ytdl import ExtractionBusyError, ExtractorPool


ROOT = Path(__file__).resolve().parents[1]


class LimitAndBuildTests(unittest.IsolatedAsyncioTestCase):
    async def test_extractor_rejects_thirteenth_outstanding_request(self):
        pool = ExtractorPool()
        for _ in range(12):
            await pool._reserve()
        with self.assertRaises(ExtractionBusyError):
            await pool._reserve()
        for _ in range(12):
            await pool._release()

    async def test_docker_context_excludes_secrets_and_audit(self):
        patterns = set(
            (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        )
        self.assertTrue(
            {".env", ".git", "audit", "tests", "scripts", "fix.py"} <= patterns
        )
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER musicbot", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertNotIn("COPY . .", dockerfile)
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        for setting in (
            "mem_limit: 768m",
            "cpus: 1.0",
            "pids_limit: 128",
            "max-size: 10m",
        ):
            self.assertIn(setting, compose)


if __name__ == "__main__":
    unittest.main()
