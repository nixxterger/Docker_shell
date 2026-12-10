"""Shared test setup: import docker_shell inside a throwaway sandbox.

The sacrificial folder and the config file live below XDG paths, so both
are redirected into a temp directory BEFORE the app module is imported.
"""

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import types
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SANDBOX = tempfile.mkdtemp(prefix="docker_shell_test_")
os.environ["XDG_DATA_HOME"] = str(Path(SANDBOX) / "xdg_data")
os.environ["XDG_CONFIG_HOME"] = str(Path(SANDBOX) / "xdg_config")
# COMPOSE_PROJECT_NAME, COMPOSE_FILE & co. of the calling shell would take
# precedence over the test projects' own files and names
for _var in [v for v in os.environ if v.startswith("COMPOSE_")]:
    del os.environ[_var]
# Keep UI strings English regardless of the machine's locale
for _var in ("LC_ALL", "LC_MESSAGES"):
    os.environ.pop(_var, None)
os.environ["LANG"] = "C"


def load_app(stub_gui=True):
    """Import docker_shell. With stub_gui the GUI toolkit is replaced by
    empty modules, so no display and no customtkinter are needed."""
    if stub_gui:
        stub = types.ModuleType("customtkinter")
        stub.CTk = object
        sys.modules["customtkinter"] = stub
        tk = types.ModuleType("tkinter")
        tk.messagebox = types.ModuleType("tkinter.messagebox")
        sys.modules["tkinter"] = tk
        sys.modules["tkinter.messagebox"] = tk.messagebox
    sys.path.insert(0, str(REPO))
    import docker_shell
    logging.getLogger().setLevel(logging.ERROR)
    Path(docker_shell.TEMP_LEER).mkdir(parents=True, exist_ok=True)
    return docker_shell


def sh(cmd, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)


def project_dir(kind):
    """Directory for a throwaway compose project (not created yet).

    The directory name is different on every run and doubles as the
    project name (see compose()): a test run can never recreate or remove
    (`down -v`!) the containers and volumes of another run — or of a real
    project that happens to be called "proj"."""
    return Path(SANDBOX) / f"dstest-{kind}-{uuid.uuid4().hex[:10]}"


def compose(project, *args):
    """Run `docker compose` for a test project, under its own name. The
    name is given explicitly: derived from the directory it could be
    overridden by a COMPOSE_PROJECT_NAME from the environment or a .env."""
    return sh(["docker", "compose", "-p", Path(project).name, *args],
              cwd=project)


def remove_project(name):
    """Remove whatever a test project left behind — by its name, which is
    unique to this run. Works without its compose files, e.g. after a test
    failed half-way and they can no longer be read."""
    label = f"label=com.docker.compose.project={name}"
    ids = sh(["docker", "ps", "-aq", "--filter", label]).stdout.split()
    if ids:
        sh(["docker", "rm", "-f", "-v"] + ids)
    for kind in ("network", "volume"):
        ids = sh(["docker", kind, "ls", "-q", "--filter", label]).stdout.split()
        if ids:
            sh(["docker", kind, "rm"] + ids)


def cleanup():
    shutil.rmtree(SANDBOX, ignore_errors=True)


def skip(reason):
    """Report a suite that cannot run here and return its exit code: 0 —
    unless DOCKER_SHELL_TESTS_STRICT is set (CI), where a skipped suite
    must not count as a green run."""
    print(f"SKIP: {reason}")
    cleanup()
    return 1 if os.environ.get("DOCKER_SHELL_TESTS_STRICT") else 0


class Counter:
    """Numbered 'OK' lines like the original test script."""

    def __init__(self):
        self.passed = 0

    def ok(self, label):
        self.passed += 1
        print(f"  [{self.passed:2d}] {label}: OK")
