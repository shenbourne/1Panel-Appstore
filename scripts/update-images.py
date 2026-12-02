"""Publish immutable 1Panel packages from upstream image manifests (no Docker daemon)."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def version_key(tag):
    match = SEMVER.fullmatch(tag)
    return tuple(map(int, match.groups())) if match else None


def split_image(image):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/:@-]*", image):
        raise ValueError(f"Unsupported image reference: {image!r}")
    base = image.split("@", 1)[0]
    if ":" in base.rsplit("/", 1)[-1]:
        return tuple(base.rsplit(":", 1))
    return base, "latest"


class Registry:
    def __init__(self, executable="regctl"):
        self.executable = executable
        self.cache = {}

    def command(self, *args):
        key = tuple(args)
        if key in self.cache:
            return self.cache[key]
        for attempt in range(3):
            try:
                result = subprocess.run(
                    [self.executable, *args], capture_output=True, text=True,
                    encoding="utf-8", timeout=90, check=True,
                )
                self.cache[key] = result.stdout.strip()
                return self.cache[key]
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                if attempt == 2:
                    detail = getattr(error, "stderr", "") or str(error)
                    raise RuntimeError(f"Registry query failed: {' '.join(args)}: {detail}") from error
                time.sleep(2 ** attempt)

    def resolve(self, image, rule, previous=None):
        repository, source_tag = split_image(image)
        tag = source_tag
        mode = rule.get("mode", "channel")
        if mode == "semver":
            pattern = re.compile(rule.get("pattern", r"v?\d+\.\d+\.\d+"))
            candidates = [t for t in self.command("tag", "ls", repository).splitlines()
                          if version_key(t) is not None and pattern.fullmatch(t)]
            floor = version_key((previous or {}).get("tag", source_tag))
            if floor:
                candidates = [t for t in candidates if version_key(t) >= floor]
            if not candidates:
                raise ValueError(f"No eligible stable version for {repository}")
            tag = max(candidates, key=lambda t: (version_key(t), t))
        elif mode != "channel":
            raise ValueError(f"Unknown update mode: {mode}")
        digest = self.command("image", "digest", f"{repository}:{tag}")
        if not DIGEST.fullmatch(digest):
            raise ValueError(f"Invalid registry digest for {repository}:{tag}")
        immutable = f"{repository}@{digest}"
        manifest = json.loads(self.command("manifest", "get", immutable, "--format", "raw-body"))
        if "manifests" in manifest:
            platforms = {f"{p.get('os')}/{p.get('architecture')}"
                         for m in manifest["manifests"] if (p := m.get("platform"))}
        else:
            config = json.loads(self.command("image", "inspect", immutable))
            platforms = {f"{config.get('os')}/{config.get('architecture')}"}
        # Keep human-readable version tags; moving channels are recorded in release.json only.
        pinned = f"{repository}:{tag}@{digest}" if version_key(tag) else immutable
        return {"source": image, "tag": tag, "digest": digest, "image": pinned,
                "platforms": sorted(p for p in platforms if p.startswith("linux/"))}


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def template_digest(template, policy, architectures):
    digest = hashlib.sha256(json.dumps([policy, architectures], sort_keys=True).encode())
    for path in sorted(template.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Template symlinks are not supported: {path}")
        if path.is_file():
            digest.update(path.relative_to(template).as_posix().encode() + b"\0")
            digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def release_version(base, now):
    # Three numeric components, sortable by 1Panel: year, month/day, UTC time.
    parts = (now.year, int(now.strftime("%m%d")), int(now.strftime("%H%M%S")))
    existing = [tuple(map(int, p.name.split("."))) for p in base.iterdir()
                if p.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", p.name)]
    if existing and parts <= max(existing):
        previous = max(existing)
        parts = (*previous[:2], previous[2] + 1)
    return ".".join(map(str, parts))


def plan_app(root, app, policy, registry, previous, now):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", app):
        raise ValueError(f"Invalid application key: {app}")
    template = root / "templates" / app
    base = root / "apps" / app
    meta = yaml.safe_load((base / "data.yml").read_text(encoding="utf-8"))["additionalProperties"]
    architectures = meta["architectures"]
    template_hash = template_digest(template, policy, architectures)
    compose = yaml.safe_load((template / "docker-compose.yml").read_text(encoding="utf-8"))
    rules = policy.get("services", {})
    if set(rules) - set(compose["services"]):
        raise ValueError(f"Configured services missing from {app} template")
    images = {}
    for service, spec in compose["services"].items():
        resolved = registry.resolve(spec["image"], rules.get(service, {}),
                                    previous.get("images", {}).get(service))
        missing = {f"linux/{arch}" for arch in architectures} - set(resolved["platforms"])
        if missing:
            raise ValueError(f"{service}: image does not support declared architectures {sorted(missing)}")
        images[service] = resolved
        spec["image"] = resolved["image"]
    fingerprint = hashlib.sha256(json.dumps([template_hash, images], sort_keys=True).encode()).hexdigest()
    if fingerprint == previous.get("fingerprint"):
        target = base / previous["version"]
        if not (target / "release.json").is_file():
            raise ValueError(f"Published package is missing: {target}")
        # Detect edits to an existing generated release rather than silently accepting corruption.
        if yaml.safe_load((target / "docker-compose.yml").read_text(encoding="utf-8")) != compose:
            raise ValueError(f"Published Compose differs from release state: {target}")
        return None
    version = release_version(base, now)
    release = {"version": version, "published_at": now.isoformat(), "fingerprint": fingerprint,
               "template_sha256": template_hash, "images": images}
    return {"app": app, "template": template, "target": base / version,
            "compose": compose, "release": release}


def publish(plan):
    target = plan["target"]
    if target.exists():
        raise ValueError(f"Refusing to overwrite a published version: {target}")
    # Copy all parameters, mounted config files and hooks as a single complete package.
    with tempfile.TemporaryDirectory(prefix="appstore-release-") as temporary:
        staged = Path(temporary) / "package"
        shutil.copytree(plan["template"], staged)
        (staged / "docker-compose.yml").write_text(
            yaml.safe_dump(plan["compose"], sort_keys=False, allow_unicode=True), encoding="utf-8")
        write_json(staged / "release.json", plan["release"])
        shutil.copytree(staged, target)


def update_readme(root, app, version):
    path = root / "README.md"
    text = path.read_text(encoding="utf-8")
    pattern = rf'(<a href="apps/{re.escape(app)}/README\.md">.*?<code>)[^<]+(</code>)'
    text, count = re.subn(pattern, lambda m: m[1] + version + m[2], text, count=1, flags=re.S)
    if count != 1:
        raise ValueError(f"README card missing for {app}")
    path.write_text(text, encoding="utf-8")


def run(root, registry, apply=False, now=None):
    now = now or datetime.now(timezone.utc)
    config = yaml.safe_load((root / ".github/image-releases.yml").read_text(encoding="utf-8"))["apps"]
    catalog = (root / "apps.txt").read_text(encoding="utf-8").splitlines()
    if set(config) != set(catalog):
        raise ValueError("image-releases.yml must cover exactly the applications in apps.txt")
    state_path = root / ".github/image-state.json"
    state = read_json(state_path, {"schema": 1, "apps": {}})
    if state.get("schema") != 1:
        raise ValueError("Unsupported image release state schema")
    report = {"published": [], "unchanged": [], "errors": {}}
    for app, policy in config.items():
        print(f"Checking {app}", flush=True)
        try:
            plan = plan_app(root, app, policy or {}, registry, state["apps"].get(app, {}), now)
            if plan is None:
                report["unchanged"].append(app)
                continue
            if apply:
                publish(plan)
                update_readme(root, app, plan["release"]["version"])
                state["apps"][app] = plan["release"]
                write_json(state_path, state)
            report["published"].append({"app": app, "version": plan["release"]["version"],
                                        "images": plan["release"]["images"]})
            print(f"{'Published' if apply else 'Would publish'} {app}: {plan['release']['version']}", flush=True)
        except (ValueError, KeyError, OSError, RuntimeError, yaml.YAMLError) as error:
            report["errors"][app] = str(error)
            print(f"ERROR {app}: {error}", flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write packages and persistent state (default: preview)")
    parser.add_argument("--regctl", default="regctl", help="Path to the registry client")
    parser.add_argument("--report", type=Path, help="Write a JSON run report outside the catalog")
    args = parser.parse_args()
    report = run(ROOT, Registry(args.regctl), apply=args.apply)
    if args.report:
        write_json(args.report, report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as output:
            output.write("## Image package publication\n\n")
            for item in report["published"]:
                output.write(f"- {item['app']}: {item['version']}\n")
            output.write(f"\nUnchanged: {len(report['unchanged'])}; failed: {len(report['errors'])}.\n")
            for app, error in report["errors"].items():
                output.write(f"\n### {app}\n\n```text\n{error}\n```\n")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
