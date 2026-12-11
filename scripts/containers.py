"""Use the same OCI images with Podman or Docker Desktop, without Compose."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
LABEL = "io.quote-intake.project"
RUNTIME_KEYS = (
    "AZURE_TENANT_ID", "API_ENTRA_CLIENT_ID", "MISTRAL_DOCUMENT_AI_ENDPOINT",
    "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME", "MODEL_DEPLOYMENT_NAME",
    "AZURE_AI_PROJECT_NAME", "AZURE_AI_PROJECT_ENDPOINT",
)


class ContainerError(RuntimeError):
    pass


class Engine:
    def __init__(self, name: str):
        executable = shutil.which(name)
        if not executable:
            raise ContainerError(f"{name} is missing; install/start the selected engine first")
        self.name, self.executable = name, executable

    def run(self, *args: str, interactive=False) -> str:
        result = subprocess.run(
            [self.executable, *args], cwd=ROOT, text=True, check=False,
            capture_output=not interactive,
        )
        if result.returncode:
            if result.stderr:
                print(result.stderr, file=sys.stderr)
            raise ContainerError(f"{self.name} {' '.join(args[:2])} failed")
        return result.stdout.strip() if result.stdout else ""

    def cache_mount(self, project: str) -> str:
        # Podman adjusts this dedicated named volume for its rootless user map.
        suffix = ":U" if self.name == "podman" else ""
        return f"{project}-azure:/home/runtime/.azure{suffix}"


def project_name(path: Path) -> str:
    stem = re.sub(r"[^a-z0-9-]", "-", path.name.lower().removeprefix(".env_")).strip("-")
    if not stem or len(stem) > 40:
        raise ContainerError("Use a short environment filename such as .env_dev")
    identity = hashlib.sha256(str(path.resolve()).lower().encode()).hexdigest()[:8]
    return f"qih-{stem}-{identity}"


def ensure_cache(engine: Engine, project: str) -> None:
    name = project + "-azure"
    volumes = engine.run("volume", "ls", "--format", "{{.Name}}").splitlines()
    if name in volumes:
        info = json.loads(engine.run("volume", "inspect", name))[0]
        if (info.get("Labels") or {}).get(LABEL) != project:
            raise ContainerError("Refusing to mount an authentication volume not owned by this project")
    else:
        engine.run("volume", "create", "--label", f"{LABEL}={project}", name)


def load_runtime(path: Path) -> dict[str, str]:
    if not path.is_file() or not path.name.startswith(".env_"):
        raise ContainerError("Supply an existing private .env_<environment> file")
    values = dotenv_values(path, interpolate=False)
    if any(re.search(r"secret|password|api.?key|access.?token|connection.?string", k, re.I) for k in values):
        raise ContainerError("Credentials are not allowed in environment files")
    config = {k: values.get(k, "") for k in RUNTIME_KEYS}
    if any(not isinstance(value, str) or not value.strip() for value in config.values()):
        raise ContainerError("Fill tenant/API client IDs, Foundry account/project endpoints, project name and both deployment names")
    return config


def build(engine: Engine, index_url: str | None = None) -> None:
    options = []
    if index_url:
        parsed = urlsplit(index_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ContainerError("Package mirror must be an HTTPS URL without credentials or query parameters")
        options = ["--build-arg", f"PIP_INDEX_URL={index_url}"]
    for service in ("api", "ui"):
        engine.run(
            "build", "--target", "local", "--tag", f"quote-intake-{service}:local",
            *options, "--file", str(ROOT / service / "Dockerfile"), str(ROOT), interactive=True,
        )


def container_labels(engine: Engine, name: str) -> dict | None:
    names = engine.run("container", "ls", "--all", "--format", "{{.Names}}").splitlines()
    if name not in names:
        return None
    result = json.loads(engine.run("container", "inspect", name))
    return result[0]["Config"].get("Labels") or {}


def down(engine: Engine, project: str) -> None:
    for service in ("ui", "api"):
        name = f"{project}-{service}"
        labels = container_labels(engine, name)
        if labels is None:
            continue
        if labels.get(LABEL) != project:
            raise ContainerError("Refusing to remove a container not owned by this project")
        engine.run("container", "rm", "--force", name)


def start(engine: Engine, project: str, config: dict, api_port=8000, ui_port=8501, *, cache=True) -> None:
    for service in ("api", "ui"):
        if container_labels(engine, f"{project}-{service}") is not None:
            raise ContainerError("Project containers already exist; run down explicitly before up")
    env = [part for key, value in config.items() for part in ("--env", f"{key}={value}")]
    mount = ["--volume", engine.cache_mount(project)] if cache else []
    engine.run(
        "run", "--detach", "--name", f"{project}-api", "--label", f"{LABEL}={project}",
        "--publish", f"127.0.0.1:{api_port}:8000", "--publish", f"127.0.0.1:{ui_port}:8501",
        "--env", "AZURE_HOSTED=false", *env, *mount, "quote-intake-api:local",
    )
    engine.run(
        "run", "--detach", "--name", f"{project}-ui", "--label", f"{LABEL}={project}",
        "--network", f"container:{project}-api", "--env", "API_URL=http://localhost:8000",
        "--env", "AZURE_HOSTED=false", *env, *mount, "quote-intake-ui:local",
    )


def wait_http(url: str, expected=200) -> None:
    for attempt in range(30):
        try:
            with urlopen(url, timeout=3) as response:
                status = response.status
        except HTTPError as exc:
            status = exc.code
        except (URLError, TimeoutError, OSError):
            status = None
        if status == expected:
            return
        if attempt != 29:
            time.sleep(2)
    raise ContainerError(f"Readiness failed for {url}; expected HTTP {expected}, received {status}")


def smoke(engine: Engine) -> None:
    project = "qih-smoke-" + uuid.uuid4().hex[:8]
    # Synthetic identifiers; no sign-in, document upload or Azure call occurs.
    config = {
        "AZURE_TENANT_ID": "11111111-1111-4111-8111-111111111111",
        "API_ENTRA_CLIENT_ID": "22222222-2222-4222-8222-222222222222",
        "MISTRAL_DOCUMENT_AI_ENDPOINT": "https://example.cognitiveservices.azure.com",
        "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "test-ocr", "MODEL_DEPLOYMENT_NAME": "test-text",
        "AZURE_AI_PROJECT_NAME": "smoke-test",
        "AZURE_AI_PROJECT_ENDPOINT": "https://example.services.ai.azure.com/api/projects/smoke-test",
    }
    try:
        start(engine, project, config, api_port=18000, ui_port=18501, cache=False)
        wait_http("http://127.0.0.1:18000/health")
        wait_http("http://127.0.0.1:18000/tools/ocr", 401)
        wait_http("http://127.0.0.1:18501/_stcore/health")
        for service in ("api", "ui"):
            engine.run("exec", f"{project}-{service}", "az", "version", "--output", "json")
        engine.run(
            "exec", f"{project}-ui", "python", "-c",
            "from streamlit.testing.v1 import AppTest; "
            "app=AppTest.from_file('ui/app.py').run(timeout=20); "
            "assert not app.exception, 'Streamlit page failed'; "
            "assert len(app.tabs)==4, 'Expected four tester tabs'",
        )
        print("PASS: API/UI readiness, four rendered tester tabs, anonymous API rejection and Azure CLI availability.")
    finally:
        down(engine, project)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("docker", "podman"), required=True)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env_dev")
    parser.add_argument("--index-url", help="Optional approved HTTPS package mirror; no credentials")
    parser.add_argument("command", choices=("build", "login", "up", "down", "smoke"))
    args = parser.parse_args()
    try:
        engine = Engine(args.engine)
        engine.run("info")
        if args.command == "build":
            build(engine, args.index_url)
        elif args.command == "smoke":
            smoke(engine)
        else:
            project = project_name(args.env_file)
            if args.command == "down":
                down(engine, project)
            else:
                config = load_runtime(args.env_file)
                ensure_cache(engine, project)
                if args.command == "login":
                    print("Azure CLI sign-in is stored only in the dedicated local volume: " + project + "-azure")
                    engine.run(
                        "run", "--rm", "--interactive", "--tty",
                        "--volume", engine.cache_mount(project), "quote-intake-api:local",
                        "az", "login", "--use-device-code", "--tenant", config["AZURE_TENANT_ID"],
                        interactive=True,
                    )
                else:
                    engine.run(
                        "run", "--rm", "--volume", engine.cache_mount(project),
                        "quote-intake-api:local", "az", "account", "show", "--query", "id", "--output", "tsv",
                    )
                    start(engine, project, config)
                    wait_http("http://127.0.0.1:8000/health")
                    wait_http("http://127.0.0.1:8501/_stcore/health")
                    print("Ready: API http://127.0.0.1:8000; Streamlit http://127.0.0.1:8501")
        return 0
    except (ContainerError, OSError, ValueError, KeyError) as exc:
        print(f"Container operation stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
