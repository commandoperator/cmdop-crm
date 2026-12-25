"""Prepare two private image build contexts from an instance commit and its pinned Core."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


GENERATED = {"node_modules", "secrets", "__pycache__", "storybook-static", "media", "staticfiles"}
PRIVATE = {".key", ".pem", ".secrets", ".p12", ".pfx", ".pyc", ".tsbuildinfo"}
DJANGO = "projects/solution/django"
WEB = "projects/solution/frontend"
DJANGO_FILES = ("api", "apps", "modules", "consumers", "tests", "manage.py", "pyproject.toml", "uv.lock")
# The Web's source check walks the stories. The public Core has none, and the check allows that.
STORIES = ("--mount=type=bind,source=checks/stories,"
           "target=/instance/core/projects/solution/frontend/apps/storybook/stories ")
WEB_FILES = ("apps/web", "apps/meet/package.json", "apps/storybook/package.json", "profiles", "packages")
WEB_INSTANCE = ("crm-instance.json", "frontend/package.json", "frontend/pnpm-lock.yaml",
                "frontend/pnpm-workspace.yaml", "frontend/apps", "frontend/packages")


# The addresses of the Core repository's own deployment. An instance that forgot to choose its own must stop, not answer as that one.
OWN = ("django/api/settings/own_deployment.py", "django/tests/test_own_deployment.py",
       f"web/core/{WEB}/apps/web/scripts/r6/own-deployment.test.mjs")

# The Core's reference tests load its own profile package, so this file stays, with addresses that belong to nobody.
OWN_WEB = f"web/core/{WEB}/packages/deployment-profiles/src/own.ts"
NOBODY = """export const productionBrand = 'Reference CRM';
export const productionOrigin = 'https://crm.reference.invalid';
export const productionDjango = 'http://reference-django:8000';
export const previewOrigins: readonly string[] = ['https://preview.reference.invalid', 'https://candidate.reference.invalid'];
"""


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)


def revision(root):
    return git(root, "rev-parse", "HEAD").decode().strip()


def copy_sources(root, commit, paths, output):
    """Read committed blobs only. No local overlays, export substitutions or linked files."""
    entries = git(root, "ls-tree", "-rz", commit, "--", *paths).split(b"\0")
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=root, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as reader:
        for entry in filter(None, entries):
            header, name = entry.split(b"\t", 1)
            mode, kind, oid = header.split()
            rel = Path(name.decode())
            if kind != b"blob" or mode not in (b"100644", b"100755") or rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Expected regular source file: {rel}")
            if rel.name in {".gitignore", ".gitkeep"}:
                continue
            if any(part.startswith(".") or part in GENERATED for part in rel.parts) or rel.suffix.lower() in PRIVATE:
                raise ValueError(f"Unexpected private or generated input: {rel}")
            reader.stdin.write(oid + b"\n")
            reader.stdin.flush()
            actual, obj_type, size = reader.stdout.readline().split()
            data = reader.stdout.read(int(size))
            if (actual, obj_type, len(data), reader.stdout.read(1)) != (oid, b"blob", int(size), b"\n"):
                raise ValueError(f"Incomplete Git blob: {rel}")
            dest = output / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(data)
            dest.chmod(int(mode, 8) & 0o777)
        reader.stdin.close()
        if reader.wait():
            raise ValueError("Cannot read the selected sources")


def recipe(core, commit, path, boundary):
    # Keep the reviewed Core base, dependency pins and runtime updates in one place.
    source = git(core, "show", f"{commit}:{path}").decode()
    if source.count(boundary) != 1:
        raise ValueError(f"Review the changed Core build steps in {path}")
    return source.split(boundary)[0]


def stage(root, output, parent, pin):
    core = root / "core"
    django, web = output / "django", output / "web"
    copy_sources(root, parent, ("crm-instance.json", "django"), django / "instance")
    copy_sources(root, parent, WEB_INSTANCE, web)
    copy_sources(core / DJANGO, pin, DJANGO_FILES, django)
    copy_sources(core / WEB, pin, WEB_FILES, web / "core" / WEB)
    copy_sources(core / WEB / "apps/storybook", pin, ("stories",), web / "checks")
    for path in OWN:
        (output / path).unlink(missing_ok=True)  # Core before 0.42 has none of them
    if (output / OWN_WEB).exists():
        (output / OWN_WEB).write_text(NOBODY)
    for path in (web / "frontend/pnpm-lock.yaml", web / "frontend/packages/deployment-profiles/src/index.ts",
                 web / "core" / WEB / "apps/web/package.json",
                 django / "instance/django/settings_web.py", django / "instance/django/deploy_facts.py",
                 django / "consumers/registry.py"):
        if not path.exists():
            raise ValueError(f"Missing committed input: {path.relative_to(output)}")

    backend = recipe(core, pin, f"{DJANGO}/Dockerfile", '\nCMD ["/opt/venv/bin/python", "-m", "api.schema_gate", "serve"]')
    # The reference Dockerfile through Core 0.11.0 did not include the app registry.
    if "COPY --chown=1000:1000 consumers consumers" not in backend.splitlines():
        backend += "\nCOPY --chown=1000:1000 consumers /app/consumers"
    (django / "Dockerfile").write_text(backend + """
COPY --chown=1000:1000 instance /instance
ENV PYTHONPATH=/instance/django:/app DJANGO_SETTINGS_MODULE=settings_web
CMD ["/opt/venv/bin/uvicorn", "api.asgi:application", "--host", "0.0.0.0", "--port", "8000"]
""")
    frontend = recipe(core, pin, f"{WEB}/apps/web/Dockerfile", "\nWORKDIR /workspace/frontend\n")
    (web / "Dockerfile").write_text(frontend + """
WORKDIR /instance
COPY --chown=1000:1000 crm-instance.json ./
COPY --chown=1000:1000 core core
COPY --chown=1000:1000 frontend frontend
WORKDIR /instance/frontend
USER 1000:1000
ENV HOME=/tmp NEXT_TELEMETRY_DISABLED=1 CI=true
RUN pnpm --filter @reforms-crm/web... install --frozen-lockfile
CHECK
RUN pnpm --filter @reforms-crm/web build
ENV NODE_ENV=production
ENTRYPOINT []
CMD ["pnpm", "--filter", "@reforms-crm/web", "start"]
""".replace("CHECK", f"RUN {STORIES if (web / 'checks/stories').exists() else ''}pnpm --filter @reforms-crm/web check"))


def prepare(root, output):
    core = root / "core"
    output = output.parent.resolve(strict=True) / output.name
    parent, pin = revision(root), revision(core)
    if output.exists() or output.is_symlink() or output.is_relative_to(root):
        raise ValueError("Choose a new build directory outside the instance")
    subprocess.run([sys.executable, "-I", "-B", "core/projects/instance/crm_core.py", "--root", ".", "check"],
                   cwd=root, check=True)
    if git(root, "status", "--porcelain", "--untracked-files=all", "--", *WEB_INSTANCE, "django", "core"):
        raise ValueError("Commit the selected instance sources and Core pin first")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".crm-images-") as tmp:
        pair = Path(tmp) / "contexts"
        pair.mkdir(mode=0o700)
        stage(root, pair, parent, pin)
        digest = {str(f.relative_to(pair)): hashlib.sha256(f.read_bytes()).hexdigest()
                  for f in sorted(pair.rglob("*")) if f.is_file()}
        info = {"instance": parent, "core": pin, "files": digest}
        (pair / "sources.json").write_text(json.dumps(info, indent=2) + "\n")
        if (parent, pin) != (revision(root), revision(core)):
            raise ValueError("The instance or Core changed during preparation")
        pair.rename(output)
        print(f"Prepared {len(digest)} files from instance {parent} and Core {pin}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        prepare(args.instance.resolve(strict=True), args.output.absolute())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
