import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone

import yaml

SPEC = importlib.util.spec_from_file_location(
    "update_images", Path(__file__).resolve().parents[1] / "scripts/update-images.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
NOW = datetime(2026, 12, 2, 13, 17, 0, tzinfo=timezone.utc)
D1, D2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64


class FakeRegistry(MODULE.Registry):
    def __init__(self):
        self.digest = D1
        self.aux_digest = D1
        self.platforms = ["amd64", "arm64"]
        self.tags = ["v1.9.0", "v1.10.0", "v2.0.0-rc.1", "v1.10.0-alpine"]
        self.calls = []
        self.fail = False

    def command(self, *args):
        self.calls.append(args)
        if self.fail:
            raise RuntimeError("Registry unavailable")
        if args[:2] == ("tag", "ls"):
            return "\n".join(self.tags)
        if args[:2] == ("image", "digest"):
            return self.aux_digest if "example/aux" in args[2] else self.digest
        if args[:2] == ("manifest", "get"):
            return json.dumps({"manifests": [
                {"platform": {"os": "linux", "architecture": arch}}
                for arch in self.platforms
            ] + [{"platform": {"os": "unknown", "architecture": "unknown"}}]})
        raise AssertionError(args)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / ".github").mkdir()
        self.registry = FakeRegistry()
        self.seed("demo")
        self.configure({"demo": {}})

    def seed(self, app):
        template = self.root / "templates" / app
        template.mkdir(parents=True)
        compose = {"services": {
            "main": {"image": "example/main:latest", "environment": {"TOKEN": "${TOKEN}"}},
            "aux": {"image": "example/aux:stable"},
        }}
        (template / "docker-compose.yml").write_text(yaml.safe_dump(compose), encoding="utf-8")
        (template / "data.yml").write_text("additionalProperties:\n  formFields: []\n", encoding="utf-8")
        (template / "config").mkdir()
        (template / "config/example.conf").write_text("keep me", encoding="utf-8")
        base = self.root / "apps" / app
        (base / "latest").mkdir(parents=True)
        (base / "latest/docker-compose.yml").write_text("historical", encoding="utf-8")
        (base / "data.yml").write_text(yaml.safe_dump({"additionalProperties": {
            "architectures": ["amd64", "arm64"]}}), encoding="utf-8")
        readme = self.root / "README.md"
        text = readme.read_text(encoding="utf-8") if readme.exists() else ""
        readme.write_text(text + f'<a href="apps/{app}/README.md">App</a><code>latest</code>\n', encoding="utf-8")

    def configure(self, apps):
        (self.root / ".github/image-releases.yml").write_text(yaml.safe_dump({"apps": apps}), encoding="utf-8")
        (self.root / "apps.txt").write_text("\n".join(apps) + "\n", encoding="utf-8")

    def run_release(self, apply=True):
        return MODULE.run(self.root, self.registry, apply=apply, now=NOW)

    def test_preview_does_not_write_packages_or_state(self):
        report = self.run_release(False)
        self.assertEqual(len(report["published"]), 1)
        self.assertFalse((self.root / ".github/image-state.json").exists())
        self.assertEqual(len(list((self.root / "apps/demo").iterdir())), 2)

    def test_publish_pins_all_services_preserves_forms_and_history(self):
        report = self.run_release()
        version = report["published"][0]["version"]
        self.assertEqual(version, "2026.1202.131700")
        base = self.root / "apps/demo"
        compose = yaml.safe_load((base / version / "docker-compose.yml").read_text())
        self.assertEqual(compose["services"]["main"]["image"], f"example/main@{D1}")
        self.assertEqual(compose["services"]["aux"]["image"], f"example/aux@{D1}")
        self.assertEqual(compose["services"]["main"]["environment"]["TOKEN"], "${TOKEN}")
        self.assertEqual((base / "latest/docker-compose.yml").read_text(), "historical")
        self.assertEqual((base / version / "data.yml").read_bytes(),
                         (self.root / "templates/demo/data.yml").read_bytes())
        self.assertEqual((base / version / "config/example.conf").read_text(), "keep me")
        self.assertIn(version, (self.root / "README.md").read_text())

    def test_unchanged_run_does_not_republish(self):
        self.run_release()
        before = (self.root / ".github/image-state.json").read_bytes()
        report = self.run_release()
        self.assertEqual(report["published"], [])
        self.assertEqual(report["unchanged"], ["demo"])
        self.assertEqual((self.root / ".github/image-state.json").read_bytes(), before)

    def test_auxiliary_image_update_creates_new_version_even_in_same_second(self):
        self.run_release()
        self.registry.aux_digest = D2
        report = self.run_release()
        self.assertEqual(report["published"][0]["version"], "2026.1202.131701")
        self.assertTrue((self.root / "apps/demo/2026.1202.131700").is_dir())

    def test_template_change_also_publishes(self):
        self.run_release()
        (self.root / "templates/demo/config/example.conf").write_text("new config")
        self.assertEqual(len(self.run_release()["published"]), 1)

    def test_missing_architecture_blocks_app_without_advancing_state(self):
        self.run_release()
        before = (self.root / ".github/image-state.json").read_bytes()
        self.registry.platforms = ["amd64"]
        report = self.run_release()
        self.assertIn("linux/arm64", report["errors"]["demo"])
        self.assertEqual((self.root / ".github/image-state.json").read_bytes(), before)

    def test_registry_outage_does_not_create_release(self):
        self.registry.fail = True
        report = self.run_release()
        self.assertIn("demo", report["errors"])
        self.assertFalse((self.root / ".github/image-state.json").exists())

    def test_failed_app_does_not_block_other_apps(self):
        self.seed("second")
        self.configure({"demo": {"services": {"missing": {}}}, "second": {}})
        report = self.run_release()
        self.assertIn("demo", report["errors"])
        self.assertEqual(report["published"][0]["app"], "second")
        state = json.loads((self.root / ".github/image-state.json").read_text())
        self.assertEqual(set(state["apps"]), {"second"})

    def test_semver_numeric_sort_excludes_prereleases_and_variants(self):
        result = self.registry.resolve("example/main:v1.9.0", {"mode": "semver"})
        self.assertEqual(result["tag"], "v1.10.0")
        self.assertEqual(result["image"], f"example/main:v1.10.0@{D1}")

    def test_semver_will_not_downgrade_when_registry_loses_tags(self):
        self.registry.tags = ["v1.9.0"]
        with self.assertRaisesRegex(ValueError, "No eligible"):
            self.registry.resolve("example/main:v1.9.0", {"mode": "semver"}, {"tag": "v1.10.0"})

    def test_single_platform_image_inspects_pinned_reference(self):
        calls = []
        def command(*args):
            calls.append(args)
            if args[:2] == ("image", "digest"):
                return D1
            if args[:2] == ("manifest", "get"):
                return '{"config": {}}'
            return '{"os": "linux", "architecture": "amd64"}'
        self.registry.command = command
        result = self.registry.resolve("example/main:latest", {})
        self.assertEqual(result["platforms"], ["linux/amd64"])
        self.assertEqual(calls[-1], ("image", "inspect", f"example/main@{D1}"))

    def test_detects_modified_existing_release(self):
        self.run_release()
        (self.root / "apps/demo/2026.1202.131700/docker-compose.yml").write_text("services: {}")
        report = self.run_release()
        self.assertIn("differs from release state", report["errors"]["demo"])

    def test_rejects_unsafe_image_reference(self):
        with self.assertRaises(ValueError):
            MODULE.split_image("example/image:latest; touch anything")

    def test_registry_port_and_implicit_latest(self):
        self.assertEqual(MODULE.split_image("registry.example:5000/group/app:v1.2.3"),
                         ("registry.example:5000/group/app", "v1.2.3"))
        self.assertEqual(MODULE.split_image("natfrp.com/launcher"), ("natfrp.com/launcher", "latest"))


if __name__ == "__main__":
    unittest.main()
