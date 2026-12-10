#!/usr/bin/env python3
"""Unit tests for the Docker-Shell backend — no Docker, no GUI needed.

Everything here works on files in a temp directory; the docker CLI is
replaced by a fake. Its `docker compose config` answers "valid, but I tell
you nothing", so the backend falls back to reading the compose files
itself. (tests/test_e2e.py covers the same features against real
containers, with Compose resolving the files.)

Run:  python3 tests/test_unit.py
"""

import ast
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

from _common import REPO, SANDBOX, Counter, cleanup, load_app

ds = load_app()
import yaml  # noqa: E402

T = Counter()
TEMP = ds.TEMP_LEER
_n = 0


UID_GID = f"{os.getuid()}:{os.getgid()}"


def offline_backend(inspect=None, containers=None, config=("{}", "", 0)):
    """Backend without Docker.

    inspect     what `docker inspect <id>` returns for the container whose
                status is read
    containers  inspect data of the project's containers (their labels say
                how the project was started); the list may be changed
                later, like a project that changes while a window is open
    config      (stdout, stderr, rc) of every `docker compose ... config`,
                or a function of the command line returning that
    Every command line is recorded in b.calls."""
    b = ds.DockerBackend()
    b.calls = []
    b.config = config
    b.containers = containers if containers is not None else []

    def fake_run(cmd, timeout=30, cwd=None, stdin=None):
        ids = [f"c{i}" for i in range(len(b.containers))]
        b.calls.append(list(cmd))
        if cmd[:2] == ["docker", "compose"] and "config" in cmd:
            return b.config(cmd) if callable(b.config) else b.config
        if cmd[:2] == ["docker", "compose"] and "up" in cmd:
            return "", "", 0
        if cmd[:2] == ["docker", "ps"]:
            return " ".join(ids), "", 0
        if cmd[:2] == ["docker", "inspect"]:
            if ids and cmd[2:] == ids:
                return json.dumps(b.containers), "", 0
            if inspect is not None:
                return json.dumps([inspect]), "", 0
        return "", "docker not found", -2

    b._run = fake_run
    b._up = lambda compose_dir: (True, None)      # the start itself
    return b


def labelled(project, service, config_files, env_file="", working_dir="",
             cid="c0ffee000000"):
    """Inspect data of a running compose container."""
    return {"Id": cid * 5, "State": {"Running": True}, "Config": {"Labels": {
        "com.docker.compose.project": project,
        "com.docker.compose.service": service,
        "com.docker.compose.project.config_files": config_files,
        "com.docker.compose.project.environment_file": env_file,
        "com.docker.compose.project.working_dir": working_dir,
        "com.docker.compose.oneoff": "False"}}}


def project(compose_text, folders=("data",)):
    """New project directory with a compose.yaml; @P@ = project path."""
    global _n
    _n += 1
    p = Path(SANDBOX) / f"unit{_n:02d}"
    p.mkdir()
    for f in folders:
        (p / f).mkdir(parents=True)
    (p / "compose.yaml").write_text(compose_text.replace("@P@", str(p)))
    return p


def override(p):
    return ds.load_compose_yaml(p / "compose.override.yaml")


def volumes(p, service="app"):
    return override(p)["services"][service].get("volumes", [])


def cfg(folder, mode, ram=0, **extra):
    return dict({"target_folder": str(folder), "mount_mode": mode,
                 "ram_limit_gb": ram}, **extra)


def files(p):
    """Every file of a project directory with its content."""
    return {f.name: f.read_bytes() for f in sorted(p.iterdir()) if f.is_file()}


def expect(error, action, *needles):
    """`action()` must raise `error` (with the given text in its message)."""
    try:
        action()
    except error as e:
        for needle in needles:
            assert needle in str(e), (needle, str(e))
        return e
    raise AssertionError(f"{error.__name__} was not raised")


SIMPLE = ("services:\n  app:\n    image: alpine\n    volumes:\n"
          "      - @P@/data:/data\n")


# ── YAML layer ───────────────────────────────────────────────────

def test_yaml_roundtrip_keeps_compose_values():
    src = (
        "# comment\n"
        "x-common: &common\n"
        "  restart: unless-stopped\n"
        "services:\n"
        "  app:\n"
        "    <<: *common\n"
        "    image: alpine\n"
        "    ports:\n"
        "      - 22:22\n"
        "      - 2222:22\n"
        "      - \"8080:80\"\n"
        "    environment:\n"
        "      DEBUG: on\n"
        "      FLAG: yes\n"
        "      ZIP: \"01234\"\n"
        "      TRUE_TEXT: \"true\"\n"
        "      REAL_BOOL: true\n"
        "      EMPTY:\n"
        "      NAME: Müller\n"
        "    cpus: 0.5\n"
        "    mem_limit: 1e9\n"
        "    user: \"1000:50\"\n"
        "    configs:\n"
        "      - source: c\n"
        "        mode: 0440\n"
        "    command: |\n"
        "      sh -c 'echo a\n"
        "      echo b'\n"
    )
    p = Path(SANDBOX) / "roundtrip.yaml"
    p.write_text(src)
    data = ds.load_compose_yaml(p)
    out = ds.dump_compose_yaml(data)
    app = ds.yaml.load(out, Loader=ds._ComposeLoader)["services"]["app"]

    # Plain scalars come back as the same plain text ...
    for needle in ("- 22:22\n", "- 2222:22\n", "DEBUG: on\n", "FLAG: yes\n",
                   "cpus: 0.5\n", "mem_limit: 1e9\n", "mode: 0440\n",
                   "REAL_BOOL: true\n", "NAME: Müller\n"):
        assert needle in out, (needle, out)
    # ... and strings that were quoted stay quoted where it matters
    for needle in ("ZIP: '01234'", "TRUE_TEXT: 'true'", "user: '1000:50'",
                   "'8080:80'"):
        assert needle in out, (needle, out)
    assert app["environment"]["EMPTY"] is None
    assert app["restart"] == "unless-stopped"       # merge key resolved
    assert app["command"] == "sh -c 'echo a\necho b'\n"
    assert "&" not in out and "*" not in out        # no anchors invented
    assert ds.load_compose_yaml(p) == ds.yaml.load(out, Loader=ds._ComposeLoader)

    # The stock PyYAML round trip is what used to corrupt these files
    stock = yaml.safe_load(src)["services"]["app"]
    assert stock["ports"][0] == 1342 and stock["environment"]["DEBUG"] is True
    T.ok("YAML round trip keeps ports, on/yes, octal and quoted strings")


def test_yaml_reset_tag():
    text = ds.dump_compose_yaml({"services": {"a": {"networks": ds.RESET}}})
    assert "networks: !reset" in text, text
    back = ds.yaml.load(text, Loader=ds._ComposeLoader)
    assert back["services"]["a"]["networks"] is ds.RESET
    T.ok("!reset tag is written and read back")


# ── Translations / metadata ──────────────────────────────────────

def test_translations_complete():
    source = (REPO / "docker_shell.py").read_text(encoding="utf-8")
    used = set()
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "tr" and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            used.add(node.args[0].value)
    # labels that reach tr() through a variable
    used |= {label for label, _ in ds.MOUNT_MODES}
    used |= {"Web / Network", "Memory limit (RAM)", "Mount mode",
             "Window position", "UI size", "Language", "Adding new folders",
             "Default mode for new folders", "Network toggle affects",
             "Run container as your user"}
    missing = sorted(used - set(ds._DE))
    assert not missing, f"no German translation for: {missing}"
    unused = sorted(set(ds._DE) - used)
    assert not unused, f"translations without a UI string: {unused}"
    for key, value in ds._DE.items():
        assert key.count("{}") == value.count("{}"), key
        assert ("{name}" in key) == ("{name}" in value), key

    template = yaml.safe_load(
        (REPO / "lang" / "TEMPLATE.yml.example").read_text(encoding="utf-8"))
    assert set(template) == set(ds._DE), (
        "lang/TEMPLATE.yml.example out of sync: "
        f"missing {sorted(set(ds._DE) - set(template))}, "
        f"extra {sorted(set(template) - set(ds._DE))}")
    assert all(k == v for k, v in template.items())
    T.ok("every UI string has a German translation and is in the template")


def test_version_consistent():
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    version = re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1)
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    newest = re.search(r"^## (\S+)", changelog, re.M).group(1)
    assert ds.__version__ == version == newest, (ds.__version__, version, newest)
    requires = re.search(r'requires-python = ">=([\d.]+)"', pyproject).group(1)
    assert f"Python ≥ {requires}" in (REPO / "README.md").read_text(encoding="utf-8")
    T.ok("version and Python requirement agree across files")


# ── Override generation ──────────────────────────────────────────

def test_other_folders_keep_their_settings():
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - @P@/docs:/docs\n      - @P@/code:/code\n",
                folders=("docs", "code"))
    b = offline_backend()
    b.write_override(str(p), "app", cfg(p / "docs", "masked"))
    b.write_override(str(p), "app", cfg(p / "code", "ro"))
    vols = volumes(p)
    assert f"{TEMP}:/docs:ro" in vols, vols          # mask of docs survived
    assert f"{p}/code:/code:ro" in vols, vols
    b.write_override(str(p), "app", cfg(p / "code", "rw"))
    assert f"{TEMP}:/docs:ro" in volumes(p)
    T.ok("configuring a second folder keeps the first folder's mask")


def test_other_services_keep_their_settings():
    p = project("services:\n  a:\n    image: alpine\n    volumes:\n"
                "      - @P@/data:/a\n  b:\n    image: alpine\n    volumes:\n"
                "      - @P@/data:/b\n")
    b = offline_backend()
    b.write_override(str(p), "a", cfg(p / "data", "masked", ram=1))
    b.write_override(str(p), "b", cfg(p / "data", "rw", ram=2))
    ov = override(p)["services"]
    assert ov["a"]["volumes"] == [f"{TEMP}:/a:ro"], ov
    assert ov["a"]["deploy"]["resources"]["limits"]["memory"] == "1G"
    assert ov["b"]["deploy"]["resources"]["limits"]["memory"] == "2G"
    T.ok("configuring a second service keeps the first service's settings")


def test_masks_read_only_and_nesting():
    p = project(SIMPLE, folders=("data/sub1", "data/sub2"))
    (p / "data" / "link").symlink_to(p / "data" / "sub1")
    b = offline_backend()
    b.write_override(str(p), "app", cfg(p / "data", "main_only"))
    assert volumes(p) == [f"{p}/data:/data:ro", f"{TEMP}:/data/sub1:ro",
                          f"{TEMP}:/data/sub2:ro"], volumes(p)

    # a subfolder with its own setting wins over the generated sub-mask
    b.write_override(str(p), "app", cfg(p / "data" / "sub1", "rw"))
    assert f"{p}/data/sub1:/data/sub1" in volumes(p)
    assert f"{TEMP}:/data/sub1:ro" not in volumes(p)

    # new subfolders are picked up by the next apply
    (p / "data" / "sub3").mkdir()
    b.write_override(str(p), "app", cfg(p / "data" / "sub1", "rw"))
    assert f"{TEMP}:/data/sub3:ro" in volumes(p)

    # nothing may be mounted below a masked folder
    b.write_override(str(p), "app", cfg(p / "data", "masked"))
    assert volumes(p) == [f"{TEMP}:/data:ro"], volumes(p)
    # ... but the subfolder's setting is not forgotten
    b.write_override(str(p), "app", cfg(p / "data", "rw"))
    assert volumes(p) == [f"{p}/data:/data", f"{p}/data/sub1:/data/sub1"]

    # "Unmask" (reset_subtree) clears the subfolder settings as well
    b.write_override(str(p), "app", cfg(p / "data", "ro", reset_subtree=True))
    assert volumes(p) == [f"{p}/data:/data:ro"], volumes(p)
    T.ok("masks are read-only; nesting rules for subfolders")


def test_hidden_subfolder_survives_parent_apply():
    p = project(SIMPLE, folders=("data/sub1",))
    b = offline_backend()
    b.write_override(str(p), "app", cfg(p / "data" / "sub1", "masked"))
    assert volumes(p) == [f"{TEMP}:/data/sub1:ro"]
    b.write_override(str(p), "app", cfg(p / "data", "rw", ram=2))
    assert f"{TEMP}:/data/sub1:ro" in volumes(p), volumes(p)
    T.ok("OK on the parent folder keeps an individually hidden subfolder")


def test_legacy_override_is_migrated():
    p = project(SIMPLE, folders=("data/sub1", "data/sub2", "extra"))
    legacy = {
        "services": {"app": {
            "user": UID_GID,
            "logging": {"driver": "json-file",
                        "options": {"max-size": "10m", "max-file": "3"}},
            "volumes": [f"{p}/data:/data:ro", f"{TEMP}:/data/sub1",
                        f"{TEMP}:/data/sub2", f"{TEMP}:/mnt/extra"],
            "deploy": {"resources": {"limits": {"memory": "2G"}}},
        }},
        "x-docker-shell": {"mounts": {f"{p}/extra": "/mnt/extra"}},
    }
    (p / "compose.override.yaml").write_text(yaml.dump(legacy, sort_keys=False))
    b = offline_backend()
    state = b._load_state(str(p))
    folders = state["services"]["app"]["folders"]
    assert folders["/data"] == {"host": f"{p}/data", "mode": "main_only"}
    assert folders["/mnt/extra"] == {"host": f"{p}/extra", "mode": "masked"}
    assert state["services"]["app"]["ram"] == "2G"

    # the next change rewrites the file in the new format, nothing is lost
    b.write_override(str(p), "app", cfg(p / "extra", "ro", ram=2))
    vols = volumes(p)
    assert f"{TEMP}:/data/sub1:ro" in vols and f"{p}/extra:/mnt/extra:ro" in vols
    assert override(p)["x-docker-shell"]["version"] == ds.STATE_VERSION
    T.ok("override written by v1.3 is migrated without losing settings")


def test_foreign_override_is_protected():
    p = project(SIMPLE)
    own = "services:\n  app:\n    environment:\n      MINE: 1   # my own override\n"
    (p / "compose.override.yaml").write_text(own)
    b = offline_backend()
    try:
        b.write_override(str(p), "app", cfg(p / "data", "masked"))
        raise AssertionError("foreign override was overwritten")
    except ds.ForeignOverrideError as e:
        assert e.path == p / "compose.override.yaml"
    assert (p / "compose.override.yaml").read_text() == own
    # read-only paths do not trip over it
    assert b.find_orphaned_masks(str(p), "app") == []
    assert b.resolve_dest_any(str(p), "app", str(p / "data")) == "/data"

    # reset leaves a file that is not ours alone
    b.reset_compose(str(p))
    assert (p / "compose.override.yaml").read_text() == own

    # after the user agreed: set aside, work, and give it back on reset
    backup = b.adopt_foreign_override(str(p))
    assert backup.read_text() == own
    b.write_override(str(p), "app", cfg(p / "data", "masked"))
    assert volumes(p) == [f"{TEMP}:/data:ro"]
    b.reset_compose(str(p))
    assert (p / "compose.override.yaml").read_text() == own
    assert not backup.exists()
    T.ok("an existing override of the user is never overwritten silently")


def test_safety_defaults_respect_project():
    p = project("services:\n  app:\n    image: alpine\n    user: root\n"
                "    logging:\n      driver: journald\n    volumes:\n"
                "      - @P@/data:/data\n  plain:\n    image: alpine\n")
    b = offline_backend()
    b.write_override(str(p), "app", cfg(p / "data", "ro"))
    b.write_override(str(p), "plain", cfg(p / "data", "ro"))
    ov = override(p)["services"]
    assert "user" not in ov["app"] and "logging" not in ov["app"], ov["app"]
    assert ov["plain"]["user"] == b.uid_gid
    assert ov["plain"]["logging"]["driver"] == "json-file"

    ds._CFG["run_as_user"] = False
    try:
        b.write_override(str(p), "plain", cfg(p / "data", "ro"))
        assert "user" not in override(p)["services"]["plain"]
    finally:
        ds._CFG.pop("run_as_user")
    T.ok("user/logging defaults never override the project; opt-out works")


# ── Make permanent / reset / remove share ────────────────────────

def test_permanently_hidden_folder_can_be_shown_again():
    p = project(SIMPLE)
    b = offline_backend()
    c = cfg(p / "data", "masked")
    b.persist_to_main(str(p), "app", c)
    b.write_override(str(p), "app", c)
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert main["services"]["app"]["volumes"] == [f"{TEMP}:/data:ro"]
    assert main["x-docker-shell"]["masked"]["app"] == {f"{p}/data": "/data"}
    # the folder is still known at its container path ...
    assert b.resolve_container_dest(str(p), "app", str(p / "data")) == "/data"
    (p / "compose.override.yaml").unlink()
    assert b.resolve_dest_any(str(p), "app", str(p / "data")) == "/data"
    # ... so switching back mounts the real folder at /data again
    b.write_override(str(p), "app", cfg(p / "data", "rw"))
    assert volumes(p) == [f"{p}/data:/data"], volumes(p)
    # and making THAT permanent cleans the bookkeeping up
    b.persist_to_main(str(p), "app", cfg(p / "data", "rw"))
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert main["services"]["app"]["volumes"] == [f"{p}/data:/data"]
    assert "x-docker-shell" not in main
    T.ok("'Make permanent' + hidden keeps the folder's container path")


def test_make_permanent_survives_reset_and_keeps_values():
    p = project("# my project\nservices:\n  app:\n    image: alpine\n"
                "    ports:\n      - 22:22\n    environment:\n      DEBUG: on\n"
                "      ZIP: \"01234\"\n    volumes:\n      - @P@/data:/data\n")
    original = (p / "compose.yaml").read_text()
    b = offline_backend()
    c = cfg(p / "data", "ro", ram=2)
    b.persist_to_main(str(p), "app", c)
    b.write_override(str(p), "app", c)
    assert b._backup_path(str(p)).read_text() == original
    ok, err = b.reset_compose(str(p))
    assert ok, err
    assert not (p / "compose.override.yaml").exists()
    text = (p / "compose.yaml").read_text()
    assert f"- {p}/data:/data:ro\n" in text, text          # survived the reset
    assert "memory: '2G'" in text or "memory: 2G" in text, text
    for needle in ("- 22:22\n", "DEBUG: on\n", "ZIP: '01234'\n"):
        assert needle in text, (needle, text)               # values untouched
    T.ok("'Make permanent' survives a reset; other values stay as written")


def test_remove_share():
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - @P@/data:/data\n      - @P@/data/sub1:/data/sub1:ro\n",
                folders=("data/sub1", "new"))
    b = offline_backend()
    # a subfolder is part of the parent's mount: refused, nothing changes
    before = (p / "compose.yaml").read_text()
    for target in (p / "data" / "sub1", p / "data" / "sub1" / "deeper"):
        try:
            b.remove_share(str(p), "app", str(target))
            raise AssertionError("remove_share on an inherited folder passed")
        except ValueError as e:
            assert "/data" in str(e)
    assert (p / "compose.yaml").read_text() == before
    assert b.parent_mount_of(str(p), "app", str(p / "data")) is None

    # the folder itself: gone from main compose incl. mounts of subfolders
    b.write_override(str(p), "app", cfg(p / "new", "ro"))
    b.write_override(str(p), "app", cfg(p / "data", "main_only"))
    ok, err = b.remove_share(str(p), "app", str(p / "data"))
    assert ok, err
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert not main["services"]["app"].get("volumes"), main
    assert volumes(p) == [f"{p}/new:{p}/new:ro"], volumes(p)   # others stay
    T.ok("remove share: refused for inherited folders, complete otherwise")


# ── Network ──────────────────────────────────────────────────────

NET = ("# keep me\nservices:\n  app:\n    image: alpine\n    networks: [backend]\n"
       "  db:\n    image: alpine\n    network_mode: none   # on purpose\n"
       "  vpn:\n    image: alpine\n    network_mode: host\n"
       "networks:\n  backend:\n")


def test_network_isolation_lives_in_the_override():
    p = project(NET)
    original = (p / "compose.yaml").read_text()
    b = offline_backend()
    b.set_network(str(p), enable_network=False, service_name="app")
    ov = override(p)["services"]
    assert ov["app"]["network_mode"] == "none"
    assert ov["app"]["networks"] is ds.RESET       # networks: would conflict
    assert ov["vpn"]["network_mode"] == "none"
    assert "db" not in ov                           # already isolated
    assert (p / "compose.yaml").read_text() == original
    assert not b._backup_path(str(p)).exists()

    # lifting it removes only what the tool added
    b.set_network(str(p), enable_network=True, service_name="app")
    assert not (p / "compose.override.yaml").exists()
    assert (p / "compose.yaml").read_text() == original   # db stays isolated

    # explicit wish for the selected service only: lift the project's own
    b.set_network(str(p), enable_network=True, service_name="db")
    assert override(p)["services"] == {"db": {"network_mode": ds.RESET}}

    ds._CFG["network_scope"] = "service"
    try:
        b.set_network(str(p), enable_network=False, service_name="vpn")
        assert set(override(p)["services"]) == {"db", "vpn"}
    finally:
        ds._CFG.pop("network_scope")
    T.ok("network isolation: override only, main compose file untouched")


def test_legacy_network_edit_is_undone_only_when_asked():
    # v1.3 wrote network_mode: none into the main file via stock PyYAML
    original = ("# my comments\nservices:\n  app:\n    image: alpine\n"
                "    ports:\n      - 22:22\n  db:\n    image: alpine\n"
                "    network_mode: none\n")

    def legacy_project():
        p = project(original)
        data = yaml.safe_load(original)
        data["services"]["app"]["network_mode"] = "none"
        (p / ".docker_shell_compose_bak").write_text(original)
        (p / "compose.yaml").write_text(yaml.dump(data, sort_keys=False))
        return p

    # The leftover is reported — but whether it IS one cannot be known, so
    # nothing is taken out of the main file without the user's yes
    p = legacy_project()
    edited = (p / "compose.yaml").read_text()
    b = offline_backend()
    assert b.legacy_network_services(str(p)) == ["app"]
    b.set_network(str(p), enable_network=True, service_name="app")
    assert override(p)["services"] == {"app": {"network_mode": ds.RESET}}
    ok, err = b.reset_compose(str(p))
    assert ok, err
    assert (p / "compose.yaml").read_text() == edited

    # confirmed, and nothing else changed -> the untouched original is back
    b.set_network(str(p), enable_network=True, service_name="app",
                  undo_legacy_network=True)
    assert (p / "compose.yaml").read_text() == original
    assert not (p / ".docker_shell_compose_bak").exists()
    assert not (p / "compose.override.yaml").exists()

    # same through "Reset project"
    p = legacy_project()
    ok, err = offline_backend().reset_compose(str(p), undo_legacy_network=True)
    assert ok, err
    assert (p / "compose.yaml").read_text() == original

    # the file was edited since -> only the tool's own entry is removed
    p = legacy_project()
    with open(p / "compose.yaml", "a") as f:
        f.write("  extra:\n    image: alpine\n")
    offline_backend().reset_compose(str(p), undo_legacy_network=True)
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert "network_mode" not in main["services"]["app"]
    assert main["services"]["db"]["network_mode"] == "none"   # the user's own
    assert "extra" in main["services"]
    assert (p / ".docker_shell_compose_bak").exists()
    T.ok("network isolation written by v1.3 is undone precisely, on request")


def test_own_network_setting_survives_reset():
    # A project that only ever saw this version: "Make permanent" made the
    # backup, LATER the user isolates the service in the main file by hand.
    p = project(SIMPLE)
    b = offline_backend()
    b.persist_to_main(str(p), "app", cfg(p / "data", "ro"))
    assert (p / ds.BACKUP_NAME).exists()
    assert not (p / ds.LEGACY_BACKUP_NAME).exists()
    main = ds.load_compose_yaml(p / "compose.yaml")
    main["services"]["app"]["network_mode"] = "none"
    (p / "compose.yaml").write_text(ds.dump_compose_yaml(main))
    mine = (p / "compose.yaml").read_text()

    # this version never writes isolation into the main file, so its backup
    # is no evidence of anything: no question, and no removal either way
    assert b.legacy_network_services(str(p)) == []
    for undo in (False, True):
        ok, err = b.reset_compose(str(p), undo_legacy_network=undo)
        assert ok, err
        assert (p / "compose.yaml").read_text() == mine
    b.set_network(str(p), enable_network=False, service_name="app")
    b.set_network(str(p), enable_network=True, service_name="app",
                  undo_legacy_network=True)
    assert ds.load_compose_yaml(p / "compose.yaml")["services"]["app"][
        "network_mode"] == "none"
    T.ok("the user's own network_mode: none in the main file survives a reset")


# ── RAM ──────────────────────────────────────────────────────────

def test_ram_limit_rendering():
    p = project("services:\n  old:\n    image: alpine\n    mem_limit: 512m\n"
                "  new:\n    image: alpine\n    deploy:\n      resources:\n"
                "        limits:\n          memory: 1G\n  none:\n    image: alpine\n")
    b = offline_backend()
    for svc in ("old", "new", "none"):
        b.write_override(str(p), svc, cfg(p / "data", "ro", ram=2))
    ov = override(p)["services"]
    assert ov["old"]["mem_limit"] == "2G" and "deploy" not in ov["old"]
    assert ov["new"]["deploy"]["resources"]["limits"]["memory"] == "2G"
    assert ov["none"]["deploy"]["resources"]["limits"]["memory"] == "2G"

    for svc in ("old", "new", "none"):
        b.write_override(str(p), svc, cfg(p / "data", "ro", ram=0))
    ov = override(p)["services"]
    assert ov["old"]["mem_limit"] is ds.RESET       # switches the limit off
    assert ov["new"]["deploy"]["resources"]["limits"]["memory"] is ds.RESET
    assert "deploy" not in ov["none"] and "mem_limit" not in ov["none"]

    # an exact limit (e.g. 512 MB read from the container) is not rounded
    b.write_override(str(p), "none", cfg(p / "data", "ro", ram=1,
                                         ram_limit_bytes=512 * ds.MIB))
    assert override(p)["services"]["none"]["deploy"]["resources"]["limits"][
        "memory"] == "512M"
    assert ds.format_memory(3 * ds.GIB) == "3G"
    assert ds.format_memory(1000) == "1000"
    T.ok("RAM limit: mem_limit vs deploy, switching off, exact values")


# ── Status ───────────────────────────────────────────────────────

def _inspect(mounts, memory=0, network="bridge"):
    return {"HostConfig": {"NetworkMode": network, "Memory": memory},
            "Mounts": mounts}


def _mount(src, dest, rw=True, kind="bind"):
    return {"Type": kind, "Source": str(src), "Destination": dest,
            "Mode": "" if rw else "ro", "RW": rw}


def test_status_mode_comes_from_the_folders_own_mount():
    p = project(SIMPLE, folders=("data/sub1", "data/sub2"))
    data = p / "data"

    def status(mounts, folder=data, **kw):
        b = offline_backend(_inspect(mounts, **kw))
        return b.get_status("cid", str(folder), str(p), "app")

    # read-write folder with ONE individually hidden subfolder
    b = offline_backend()
    b.write_override(str(p), "app", cfg(data / "sub1", "masked"))
    st = status([_mount(data, "/data"), _mount(TEMP, "/data/sub1", rw=False)])
    assert st["mount_mode"] == "rw" and st["hidden_subfolders"] == 1, st
    assert not st["inherited"] and not st["has_parent_mount"]
    # the hidden subfolder itself
    st = status([_mount(data, "/data"), _mount(TEMP, "/data/sub1", rw=False)],
                folder=data / "sub1")
    assert st["mount_mode"] == "masked" and st["has_parent_mount"], st
    # the other subfolder inherits from the parent
    st = status([_mount(data, "/data", rw=False)], folder=data / "sub2")
    assert st["mount_mode"] == "ro" and st["inherited"], st
    (p / "compose.override.yaml").unlink()

    # read-only base + sub-masks without further knowledge = main folder only
    st = status([_mount(data, "/data", rw=False),
                 _mount(TEMP, "/data/sub1", rw=False),
                 _mount(TEMP, "/data/sub2", rw=False)])
    assert st["mount_mode"] == "main_only" and st["hidden_subfolders"] == 0, st
    st = status([_mount(TEMP, "/data", rw=False)])
    assert st["mount_mode"] == "masked"
    st = status([])
    assert st["mount_mode"] is None and st["mounts"] == []

    # RAM is reported exactly, the GB value only rounded for the stepper
    st = status([_mount(data, "/data")], memory=512 * ds.MIB, network="none")
    assert st["memory_bytes"] == 512 * ds.MIB and st["memory_gb"] == 1
    assert st["is_isolated"] is True
    T.ok("status: mode from the folder's own mount, hidden subfolders counted")


def test_mount_only_known_from_the_running_container():
    # The compose file needs ${DATA_DIR}; without Compose to resolve it the
    # file alone cannot say where the folder is mounted.
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - ${DATA_DIR}/data:/media\n")
    b = offline_backend(_inspect([_mount(p / "data", "/media")]))
    assert b.resolve_container_dest(str(p), "app", str(p / "data")) is None
    st = b.get_status("cid", str(p / "data"), str(p), "app")
    assert st["mount_mode"] == "rw" and st["dest"] == "/media", st
    assert st["live_dest"] == "/media"
    # the GUI passes that path on, so the mask lands on the real mount ...
    assert st["live_dests"] == ["/media"]
    b.write_override(str(p), "app",
                     cfg(p / "data", "masked", live_dests=st["live_dests"]))
    assert volumes(p) == [f"{TEMP}:/media:ro"], volumes(p)
    # ... and the folder stays resolvable while it is hidden
    b = offline_backend(_inspect([_mount(TEMP, "/media", rw=False)]))
    st = b.get_status("cid", str(p / "data"), str(p), "app")
    assert st["mount_mode"] == "masked" and st["live_dest"] is None, st
    T.ok("a mount the compose file cannot explain is masked where it lives")


# ── The project as Compose sees it ───────────────────────────────

def test_override_file_is_the_one_compose_loads():
    # compose.yaml next to compose.override.yml is a valid pair: Compose
    # loads the first override it finds, whatever the main file is called
    p = project(SIMPLE, folders=("data", "docs"))
    b = offline_backend()
    b.write_override(str(p), "app", cfg(p / "data", "masked"))
    assert (p / "compose.override.yaml").exists()   # new file: like the main file
    (p / "compose.override.yaml").rename(p / "compose.override.yml")
    b.write_override(str(p), "app", cfg(p / "docs", "ro"))
    assert not (p / "compose.override.yaml").exists(), "second override file"
    vols = ds.load_compose_yaml(p / "compose.override.yml")["services"]["app"]["volumes"]
    assert vols == [f"{TEMP}:/data:ro", f"{p}/docs:{p}/docs:ro"], vols
    ok, err = b.reset_compose(str(p))
    assert ok and not (p / "compose.override.yml").exists(), err

    # the user's own file under that name is protected, and it comes back
    # under that name
    own = "services:\n  app:\n    environment:\n      MINE: 1\n"
    (p / "compose.override.yml").write_text(own)
    e = expect(ds.ForeignOverrideError, lambda: b.write_override(
        str(p), "app", cfg(p / "data", "masked")))
    assert e.path == p / "compose.override.yml"
    assert not (p / "compose.override.yaml").exists()
    ok, err = b.run_and_apply(
        str(p), lambda: b.write_override(str(p), "app", cfg(p / "data", "masked")),
        override="adopt")
    assert ok, err
    assert ds.load_compose_yaml(p / "compose.override.yml")["services"]["app"][
        "volumes"] == [f"{TEMP}:/data:ro"]
    assert (p / ds.OVERRIDE_BACKUP_NAME).read_text() == own
    ok, err = b.reset_compose(str(p))
    assert ok, err
    assert (p / "compose.override.yml").read_text() == own
    assert sorted(f.name for f in p.iterdir() if f.is_file()) == [
        "compose.override.yml", "compose.yaml"]

    # two override files: Compose would use only one of them -> refuse
    (p / "docker-compose.override.yml").write_text(own)
    before = files(p)
    expect(ValueError, lambda: b.write_override(
        str(p), "app", cfg(p / "data", "masked")),
        "compose.override.yml", "docker-compose.override.yml")
    ok, err = b.reset_compose(str(p))
    assert not ok and "more than one override file" in err, err
    assert files(p) == before
    T.ok("the override Compose really loads is the one read and written")


def test_project_is_addressed_the_way_it_runs():
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - @P@/data:/data\n  dbg:\n    image: alpine\n"
                "    profiles: [debug]\n")
    (p / "prod.env").write_text("X=1\n")
    head = ["docker", "compose", "-p", "custom", "--env-file", f"{p}/prod.env"]

    def config(cmd):
        if "--services" in cmd:
            return ("app\ndbg" if "--profile" in cmd else "app"), "", 0
        return "{}", "", 0

    def running(*services):
        return [labelled("custom", s, f"{p}/compose.yaml", f"{p}/prod.env",
                         str(p)) for s in services]

    # project name and env file of the running containers go into every call
    b = offline_backend(containers=running("app"), config=config)
    b.write_override(str(p), "app", cfg(p / "data", "ro"))
    checks = [c for c in b.calls if "config" in c]
    assert checks and all(c[:6] == head for c in checks), checks
    del b._up                                # the real start from here on
    ok, err = b.apply_compose(str(p))
    assert ok, err
    files_args = ["-f", f"{p}/compose.yaml", "-f", f"{p}/compose.override.yaml"]
    assert b.calls[-1] == head + files_args + ["up", "-d"], b.calls[-1]

    # a running service of a profile is not part of a plain `up`
    b = offline_backend(containers=running("app", "dbg"), config=config)
    del b._up
    ok, err = b.apply_compose(str(p))
    assert b.calls[-1] == head + files_args + ["up", "-d", "app", "dbg"], \
        b.calls[-1]

    # started with a compose file the tool does not manage: refused
    b = offline_backend(containers=[labelled(
        "custom", "app", f"{p}/compose.yaml,{p}/extra.yml", "", str(p))])
    before = files(p)
    expect(ValueError, lambda: b.write_override(
        str(p), "app", cfg(p / "data", "masked")), f"{p}/extra.yml")
    # two projects from one folder: which one?
    b = offline_backend(containers=[
        labelled("one", "app", f"{p}/compose.yaml", "", str(p)),
        labelled("two", "app", f"{p}/compose.yaml", "", str(p))])
    expect(ValueError, lambda: b.persist_to_main(
        str(p), "app", cfg(p / "data", "masked")), "one, two")
    assert files(p) == before
    T.ok("project name, env file and profiles of the running project are used")


def test_lookalike_override_is_not_taken_for_ours():
    p = project(SIMPLE)
    # What a user may well write by hand: run as me, rotate the logs.
    # v1.3 wrote exactly the same — the file alone cannot tell.
    mine = yaml.dump({"services": {"app": {
        "user": UID_GID,
        "logging": {"driver": "json-file",
                    "options": {"max-size": "10m", "max-file": "3"}}}}},
        sort_keys=False)
    ov = p / "compose.override.yaml"
    ov.write_text(mine)
    b = offline_backend()
    mask = lambda: b.write_override(str(p), "app", cfg(p / "data", "masked"))
    assert b.override_kind(str(p)) == ("unclear", ov)
    assert expect(ds.UnclearOverrideError, mask).path == ov
    ok, err = b.reset_compose(str(p))             # reset does not delete it
    assert ok and ov.read_text() == mine, err

    # answer "it is mine": set aside, given back by the reset
    ok, err = b.run_and_apply(str(p), mask, override="adopt")
    assert ok, err
    assert (p / ds.OVERRIDE_BACKUP_NAME).read_text() == mine
    assert volumes(p) == [f"{TEMP}:/data:ro"]
    ok, err = b.reset_compose(str(p))
    assert ok and ov.read_text() == mine, err
    assert not (p / ds.OVERRIDE_BACKUP_NAME).exists()

    # answer "it is Docker-Shell's": taken over
    ok, err = b.run_and_apply(str(p), mask, override="claim")
    assert ok, err
    assert override(p)["x-docker-shell"]["version"] == ds.STATE_VERSION
    assert not (p / ds.OVERRIDE_BACKUP_NAME).exists()

    # the same answer on reset removes it
    ov.write_text(mine)
    ok, err = offline_backend().reset_compose(str(p), remove_unclear_override=True)
    assert ok and not ov.exists(), err

    # anything Docker-Shell would not have written makes it plainly foreign
    for text in (mine.replace(UID_GID, "0:0"), mine.replace("10m", "50m"),
                 mine + "    environment:\n      A: b\n"):
        ov.write_text(text)
        assert b.override_kind(str(p))[0] == "foreign", text
    # ... and a mask or the tool's own key is proof of the old version
    ov.write_text(mine + f"    volumes:\n    - {TEMP}:/data\n")
    assert b.override_kind(str(p))[0] == "legacy"
    T.ok("an override that only looks like v1.3's is asked about, not taken")


# ── All or nothing ───────────────────────────────────────────────

def test_failed_change_leaves_every_file_as_it_was():
    p = project(SIMPLE, folders=("data/sub1",))
    b = offline_backend()
    b.write_override(str(p), "app", cfg(p / "data" / "sub1", "masked"))
    before = files(p)

    # Compose rejects what "Make permanent" would write: NEITHER file
    # changes (the main file used to be replaced before the check)
    b.config = ("", "services.app.volumes: invalid", 15)
    expect(ValueError, lambda: b.persist_to_main(
        str(p), "app", cfg(p / "data", "main_only")), "Compose rejects")
    assert files(p) == before

    # a check that did not run is not a passed check
    for result in (("", "Timeout after 30s", -1), ("", "no docker", -2)):
        b.config = result
        expect(ValueError, lambda: b.write_override(
            str(p), "app", cfg(p / "data", "masked")), result[1])
        assert files(p) == before
    b.config = ("{}", "", 0)

    # the project does not start with the new files: all of them come back
    seen = []

    def failing_up(compose_dir):
        seen.append(files(p))
        return len(seen) > 1, "boom"

    b._up = failing_up
    ok, err = b.run_and_apply(str(p), lambda: b.persist_to_main(
        str(p), "app", cfg(p / "data", "ro", ram=2)))
    assert not ok and "boom" in err and "was restored" in err, err
    assert seen[0] != before and seen[1] == before
    assert files(p) == before

    # ... including an override of the user that was set aside for it
    p = project(SIMPLE)
    (p / "compose.override.yaml").write_text(
        "services:\n  app:\n    environment:\n      MINE: 1\n")
    before = files(p)
    b = offline_backend()

    def boom():
        raise RuntimeError("follow-up failed")

    expect(RuntimeError, lambda: b.run_and_apply(str(p), boom, override="adopt"))
    assert files(p) == before
    seen.clear()
    b._up = failing_up
    ok, err = b.run_and_apply(
        str(p), lambda: b.write_override(str(p), "app", cfg(p / "data", "masked")),
        override="adopt")
    assert not ok and files(p) == before, err
    assert ds.OVERRIDE_BACKUP_NAME in seen[0]       # it really was set aside
    assert not list(p.glob(".docker_shell_candidate_*"))
    T.ok("a failed change puts every project file back byte for byte")


def test_two_windows_do_not_lose_each_others_changes():
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - @P@/docs:/docs\n      - @P@/code:/code\n",
                folders=("docs", "code"))
    windows = [offline_backend(), offline_backend()]
    for w in windows:
        # widen the gap between reading the state and writing it back
        def slow(cmd, _run=w._run, **kw):
            if "config" in cmd:
                time.sleep(0.1)
            return _run(cmd, **kw)
        w._run = slow
    go = threading.Barrier(2)
    errors = []

    def work(w, folder):
        try:
            go.wait()
            w.write_override(str(p), "app", cfg(folder, "masked"))
        except Exception as e:      # noqa: BLE001 — reported below
            errors.append(e)

    threads = [threading.Thread(target=work, args=(w, p / name))
               for w, name in zip(windows, ("docs", "code"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert sorted(volumes(p)) == sorted(
        [f"{TEMP}:/docs:ro", f"{TEMP}:/code:ro"]), volumes(p)

    # a window that cannot get the project says so instead of hanging
    a, other = windows
    a.lock_timeout = 0.3
    with other._locked(str(p)):
        expect(TimeoutError, lambda: a.write_override(
            str(p), "app", cfg(p / "docs", "rw")), "Another Docker-Shell window")
    a.write_override(str(p), "app", cfg(p / "docs", "rw"))    # free again
    T.ok("two windows on one project: both changes arrive, no lost mask")


# ── Folders that are reachable in more than one way ──────────────

def test_folder_mounted_twice_is_changed_everywhere():
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - @P@/data:/data\n      - @P@/data:/mirror:ro\n"
                "      - @P@:/all\n", folders=("data/sub1", "other"))
    data = p / "data"
    b = offline_backend()
    assert b.resolve_container_dests(str(p), "app", str(data)) == [
        "/data", "/mirror", "/all/data"]
    assert b.resolve_container_dest(str(p), "app", str(data)) == "/data"

    # hidden at /data only (what v1.4.0 did): the container still has it
    live = [_mount(TEMP, "/data", rw=False), _mount(data, "/mirror", rw=False),
            _mount(p, "/all")]
    st = offline_backend(_inspect(live)).get_status("cid", str(data), str(p), "app")
    assert st["mount_mode"] == "rw" and st["mount_points"] == 3, st
    assert st["dests"] == ["/data", "/mirror", "/all/data"]

    b.write_override(str(p), "app", cfg(data, "masked"))
    assert volumes(p) == [f"{TEMP}:/data:ro", f"{TEMP}:/mirror:ro",
                          f"{TEMP}:/all/data:ro"], volumes(p)
    live = [_mount(TEMP, "/data", rw=False), _mount(TEMP, "/mirror", rw=False),
            _mount(p, "/all"), _mount(TEMP, "/all/data", rw=False)]
    st = offline_backend(_inspect(live)).get_status("cid", str(data), str(p), "app")
    assert st["mount_mode"] == "masked" and st["mount_points"] == 3, st

    b.write_override(str(p), "app", cfg(data, "main_only"))
    assert volumes(p) == [
        f"{p}/data:/data:ro", f"{TEMP}:/data/sub1:ro",
        f"{p}/data:/mirror:ro", f"{TEMP}:/mirror/sub1:ro",
        f"{p}/data:/all/data:ro", f"{TEMP}:/all/data/sub1:ro"], volumes(p)

    # a path where a deeper mount shows something else is not the folder
    assert ds.DockerBackend._dests_of(
        [(data, "/data"), (p / "other", "/data/sub1")], data / "sub1") == []
    T.ok("a folder mounted at several paths is changed (and judged) at all")


def test_remove_share_follows_the_folder_not_the_spelling():
    # relative sources belong to the project directory, not to wherever
    # the tool happens to run
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - ./data:/data\n      - ./data/../data:/mirror:ro\n"
                "      - ./data/sub1:/elsewhere\n      - ./other:/other\n",
                folders=("data/sub1", "other"))
    b = offline_backend()
    ok, err = b.remove_share(str(p), "app", str(p / "data"))
    assert ok, err
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert main["services"]["app"]["volumes"] == ["./other:/other"], main

    # Compose still finds the folder in the result (an entry from extends
    # or include, say): refused, and nothing is changed
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - ./data:/data\n")
    model = {"services": {"app": {"volumes": [
        {"type": "bind", "source": f"{p}/data", "target": "/sneaky"}]}}}
    b = offline_backend(config=(json.dumps(model), "", 0))
    before = files(p)
    expect(ValueError, lambda: b.remove_share(str(p), "app", str(p / "data")),
           "cannot be removed completely", f"{p}/data -> /sneaky")
    assert files(p) == before
    T.ok("remove share finds every mount of the folder and checks the result")


# ── Leftovers of older versions ──────────────────────────────────

def test_permanent_mask_of_v13_is_resolved_and_hardened():
    # "Make permanent" + hidden in v1.3: the mask replaced the folder in
    # the main file — writable, and without a note which folder it hides
    p = project(SIMPLE)
    original = (p / "compose.yaml").read_text()
    (p / ".docker_shell_compose_bak").write_text(original)
    (p / "compose.yaml").write_text(
        f"services:\n  app:\n    image: alpine\n    volumes:\n      - {TEMP}:/data\n")
    # ... and v1.3 noted the folder in its override at a path where it
    # never was mounted (the one a NEW folder would have got)
    (p / "compose.override.yaml").write_text(yaml.dump({
        "services": {"app": {"user": UID_GID, "logging": {
            "driver": "json-file",
            "options": {"max-size": "10m", "max-file": "3"}}}},
        "x-docker-shell": {"mounts": {f"{p}/data": f"{p}/data"}},
    }, sort_keys=False))
    b = offline_backend()
    # the backup of that version still knows what was mounted there
    assert b.resolve_container_dest(str(p), "app", str(p / "data")) == "/data"
    # one container path, not two: the note of v1.3 is not a second mount
    assert "mounts" not in b._load_state(str(p))
    st = offline_backend(_inspect([_mount(TEMP, "/data")])).get_status(
        "cid", str(p / "data"), str(p), "app")
    assert st["dests"] == ["/data"] and st["mount_mode"] == "masked", st
    assert b.harden_masks(str(p)) == 1
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert main["services"]["app"]["volumes"] == [f"{TEMP}:/data:ro"], main
    assert main["x-docker-shell"]["masked"]["app"] == {f"{p}/data": "/data"}
    assert (p / ".docker_shell_compose_bak").read_text() == original
    assert not (p / ds.BACKUP_NAME).exists()        # one backup is enough
    assert b.harden_masks(str(p)) == 0

    # from now on the folder can be shown again even without that backup
    (p / ".docker_shell_compose_bak").unlink()
    b.write_override(str(p), "app", cfg(p / "data", "rw"))
    assert volumes(p) == [f"{p}/data:/data"], volumes(p)
    T.ok("permanent mask of v1.3: folder resolved, mask made read-only")


def test_unmask_reaches_masks_fixed_in_the_main_file():
    p = project(SIMPLE, folders=("data/sub1", "data/sub2"))
    b = offline_backend()
    b.persist_to_main(str(p), "app", cfg(p / "data", "main_only"))
    fixed = [f"{p}/data:/data:ro", f"{TEMP}:/data/sub1:ro", f"{TEMP}:/data/sub2:ro"]
    assert ds.load_compose_yaml(p / "compose.yaml")["services"]["app"][
        "volumes"] == fixed

    # the Unmask button: the subfolders are really back, read-only
    b.write_override(str(p), "app", cfg(p / "data", "ro", reset_subtree=True))
    assert volumes(p) == [f"{p}/data:/data:ro", f"{p}/data/sub1:/data/sub1:ro",
                          f"{p}/data/sub2:/data/sub2:ro"], volumes(p)
    # they follow the folder ...
    b.write_override(str(p), "app", cfg(p / "data", "rw"))
    assert volumes(p) == [f"{p}/data:/data", f"{p}/data/sub1:/data/sub1",
                          f"{p}/data/sub2:/data/sub2"], volumes(p)
    # ... a vanished subfolder is not mounted (Docker would create it as root)
    (p / "data" / "sub2").rmdir()
    b.write_override(str(p), "app", cfg(p / "data", "rw"))
    assert volumes(p) == [f"{p}/data:/data", f"{p}/data/sub1:/data/sub1"]
    # ... and choosing "Main folder only" again hides them again
    b.write_override(str(p), "app", cfg(p / "data", "main_only"))
    assert volumes(p) == [f"{p}/data:/data:ro", f"{TEMP}:/data/sub1:ro"]
    # the main compose file was not touched by any of this
    assert ds.load_compose_yaml(p / "compose.yaml")["services"]["app"][
        "volumes"] == fixed
    T.ok("unmask also shows subfolders that the main compose file hides")


# ── What the YAML and Compose do to values ───────────────────────

def test_shared_yaml_anchor_is_not_edited_for_all_services():
    p = project("x-limits: &limits\n  resources:\n    limits:\n      memory: 1G\n"
                "services:\n  app:\n    image: alpine\n    deploy: *limits\n"
                "    volumes:\n      - @P@/data:/data\n"
                "  other:\n    image: alpine\n    deploy: *limits\n")
    b = offline_backend()
    b.persist_to_main(str(p), "app", cfg(p / "data", "rw", ram=2))
    main = ds.load_compose_yaml(p / "compose.yaml")

    def limit(node):
        return node["resources"]["limits"]["memory"]

    assert limit(main["services"]["app"]["deploy"]) == "2G"
    assert limit(main["services"]["other"]["deploy"]) == "1G", \
        "the limit of another service changed along"
    assert limit(main["x-limits"]) == "1G"
    T.ok("a value shared through a YAML anchor is changed for one service only")


def test_dollar_and_colon_in_paths_are_taken_literally():
    p = project(SIMPLE, folders=("data", "photos$HOLIDAY", "a:b", "fresh"))
    odd, colon = p / "photos$HOLIDAY", p / "a:b"
    b = offline_backend()

    def strings(node):
        if isinstance(node, dict):
            for value in node.values():
                yield from strings(value)
        elif isinstance(node, list):
            for value in node:
                yield from strings(value)
        elif isinstance(node, str):
            yield node

    # Compose replaces $NAME in every VALUE of a compose file (also below
    # x-docker-shell), so a literal dollar sign must be written doubled
    b.write_override(str(p), "app", cfg(odd, "ro"))
    assert volumes(p) == [f"{p}/photos$$HOLIDAY:{p}/photos$$HOLIDAY:ro"]
    assert all("$" not in s.replace("$$", "") for s in strings(override(p)))
    # ... and is read back as the real path
    state = b._load_state(str(p))
    assert state["services"]["app"]["folders"][str(odd)]["host"] == str(odd)
    b.write_override(str(p), "app", cfg(odd, "masked"))
    assert volumes(p) == [f"{TEMP}:{p}/photos$$HOLIDAY:ro"]
    assert b.resolve_dest_any(str(p), "app", str(odd)) == str(odd)

    # same in the main compose file
    b.persist_to_main(str(p), "app", cfg(odd, "masked"))
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert f"{TEMP}:{p}/photos$$HOLIDAY:ro" in main["services"]["app"]["volumes"]
    assert main["x-docker-shell"]["masked"]["app"] == {
        str(odd): f"{p}/photos$$HOLIDAY"}
    b.reset_compose(str(p))
    assert b.resolve_container_dest(str(p), "app", str(odd)) == str(odd)

    # a colon needs the long volume syntax
    b.write_override(str(p), "app", cfg(colon, "ro"))
    assert {"type": "bind", "source": str(colon), "target": str(colon),
            "read_only": True,
            "bind": {"create_host_path": False}} in volumes(p), volumes(p)
    b.persist_to_main(str(p), "app", cfg(colon, "rw"))
    assert b.resolve_container_dest(str(p), "app", str(colon)) == str(colon)

    # what stays forbidden: a container path that is not absolute
    before = files(p)
    expect(ValueError, lambda: b.write_override(
        str(p), "app", cfg(p / "fresh", "rw", new_dest="relative/path")),
        "relative/path")
    assert files(p) == before
    T.ok("'$' and ':' in folder names reach Compose as literal paths")


# ── Second counter-review: check == start, every way to the folder ──

def test_start_reads_the_files_that_were_checked():
    p = project(SIMPLE)
    main, ov = f"{p}/compose.yaml", f"{p}/compose.override.yaml"
    head = ["docker", "compose", "-p", "proj"]
    b = offline_backend(containers=[
        labelled("proj", "app", main, "", str(p))])
    del b._up                                # the real start
    ok, err = b.run_and_apply(str(p), lambda: b.write_override(
        str(p), "app", cfg(p / "data", "masked", ram=1)))
    assert ok, err
    # No call leaves the choice of files to Compose: a COMPOSE_FILE in the
    # environment or in .env would decide then, and the override that was
    # checked would not be the one that is started.
    calls = [c for c in b.calls if c[:2] == ["docker", "compose"]]
    assert calls and all("-f" in c for c in calls), \
        [c for c in calls if "-f" not in c]
    assert calls[-1] == head + ["-f", main, "-f", ov, "up", "-d"], calls[-1]

    # ... and the undo starts from the files that are there after it
    ups = []
    run = b._run

    def failing_start(cmd, **kw):
        if cmd[:2] == ["docker", "compose"] and "up" in cmd:
            ups.append(list(cmd))
            return ("", "boom", 1) if len(ups) == 1 else ("", "", 0)
        return run(cmd, **kw)

    b._run = failing_start
    before = files(p)
    ok, err = b.reset_compose(str(p))
    assert not ok and "was restored" in err, err
    assert ups == [head + ["-f", main, "up", "-d"],
                   head + ["-f", main, "-f", ov, "up", "-d"]], ups
    assert files(p) == before

    # COMPOSE_FILE takes the search for the files away from Compose. The
    # tool's own calls name their files, but the user's next plain
    # `docker compose up` would start the project without the override.
    def setting(value):
        def config(cmd):
            if "--environment" in cmd:
                return f"A=1\nCOMPOSE_FILE={value}\nCOMPOSE_PROJECT_NAME=x", "", 0
            return "{}", "", 0
        return config

    b = offline_backend(config=setting("compose.yaml"))
    expect(ValueError, lambda: b.write_override(
        str(p), "app", cfg(p / "data", "ro")), "COMPOSE_FILE", main)
    del b._up
    ok, err = b.apply_compose(str(p))
    assert not ok and "COMPOSE_FILE" in err, err
    assert not [c for c in b.calls if "up" in c]
    assert files(p) == before
    # Also when it names both files. That works only as long as the
    # override exists — and a reset removes it: the tool would report
    # success and plain Compose would no longer find its files.
    b = offline_backend(config=setting("compose.yaml:compose.override.yaml"))
    expect(ValueError, lambda: b.write_override(
        str(p), "app", cfg(p / "data", "masked", ram=1)), "COMPOSE_FILE")
    ok, err = b.reset_compose(str(p))
    assert not ok and "COMPOSE_FILE" in err, err
    assert files(p) == before and (p / "compose.override.yaml").exists()
    # a Compose too old to tell: .env is read directly
    (p / ".env").write_text("FOO=1\nexport COMPOSE_FILE='compose.yaml:other.yml'\n")
    b = offline_backend(config=lambda cmd: (
        ("", "unknown flag: --environment", 1) if "--environment" in cmd
        else ("{}", "", 0)))
    expect(ValueError, lambda: b.write_override(
        str(p), "app", cfg(p / "data", "ro")), f"{p}/other.yml")
    T.ok("check, start and undo name the same files; COMPOSE_FILE is refused")


def test_project_is_looked_at_again_before_every_change():
    p = project(SIMPLE)
    (p / "prod.env").write_text("X=1\n")
    main = f"{p}/compose.yaml"
    one = labelled("one", "app", main, f"{p}/prod.env", str(p))
    two = labelled("two", "app", main, "", str(p))
    mask = lambda: b.write_override(str(p), "app", cfg(p / "data", "masked"))
    b = offline_backend(containers=[one])
    del b._up
    assert b._project_info(str(p))["names"] == ["one"]   # the window opens
    before = files(p)

    # ... and then a second project is started from the same folder
    b.containers.append(two)
    expect(ValueError, lambda: b.run_and_apply(str(p), mask), "one, two")
    b.containers[:] = [one]
    assert b._project_info(str(p), refresh=True)["names"] == ["one"]
    b.containers.append(two)
    expect(ValueError, mask, "one, two")     # also without the frame around
    ok, err = b.apply_compose(str(p))
    assert not ok and "one, two" in err, err
    assert not [c for c in b.calls if "up" in c], \
        "started without knowing which project"
    assert files(p) == before

    # A project that appears WHILE a change runs does not alter how that
    # change is checked, started (or undone): one look, kept to the end
    b.containers[:] = [one]

    def change():
        b.containers.append(two)
        mask()

    ok, err = b.run_and_apply(str(p), change)
    assert ok, err
    assert b.calls[-1][:6] == ["docker", "compose", "-p", "one",
                               "--env-file", f"{p}/prod.env"], b.calls[-1]

    # The env file the project was started with is gone: without it
    # Compose would be reading another project
    b.containers[:] = [one]
    (p / "prod.env").unlink()
    before = files(p)
    b.calls.clear()
    expect(ValueError, lambda: b.run_and_apply(
        str(p), lambda: b.write_override(str(p), "app", cfg(p / "data", "rw"))),
        "no longer exists", f"{p}/prod.env")
    assert not [c for c in b.calls if "up" in c]
    assert files(p) == before
    T.ok("the running project is looked at afresh for every change")


def test_paths_from_main_file_and_state_are_both_covered():
    # Added by the tool at one container path, later written into the main
    # compose file at another: two ways to the same folder
    p = project("services:\n  app:\n    image: alpine\n", folders=("new",))
    new = p / "new"
    b = offline_backend()
    b.write_override(str(p), "app", cfg(new, "rw", new_dest="/mnt/new"))
    assert volumes(p) == [f"{p}/new:/mnt/new"]
    (p / "compose.yaml").write_text(
        f"services:\n  app:\n    image: alpine\n    volumes:\n"
        f"      - {p}/new:/inmain\n")

    def status(live):
        return offline_backend(_inspect(live)).get_status(
            "cid", str(new), str(p), "app")

    st = status([_mount(new, "/mnt/new"), _mount(new, "/inmain")])
    assert st["dests"] == ["/inmain", "/mnt/new"] and st["mount_points"] == 2, st
    assert b.resolve_dest_any(str(p), "app", str(new)) == "/inmain"

    b.write_override(str(p), "app", cfg(new, "masked"))
    assert volumes(p) == [f"{TEMP}:/inmain:ro", f"{TEMP}:/mnt/new:ro"], volumes(p)
    # hidden at one of them only is not hidden
    st = status([_mount(TEMP, "/inmain", rw=False), _mount(new, "/mnt/new")])
    assert st["mount_mode"] == "rw", st

    # a mount only the running container knows is a way in as well
    st = status([_mount(TEMP, "/inmain", rw=False),
                 _mount(TEMP, "/mnt/new", rw=False),
                 _mount(new, "/sneaky", rw=False)])
    assert st["mount_mode"] == "ro" and st["live_dests"] == ["/sneaky"], st
    assert st["dests"] == ["/inmain", "/mnt/new", "/sneaky"]
    b.write_override(str(p), "app",
                     cfg(new, "masked", live_dests=st["live_dests"]))
    assert volumes(p) == [f"{TEMP}:/inmain:ro", f"{TEMP}:/sneaky:ro",
                          f"{TEMP}:/mnt/new:ro"], volumes(p)

    ok, err = b.remove_share(str(p), "app", str(new))
    assert ok, err
    assert "volumes" not in override(p)["services"]["app"], override(p)
    assert not ds.load_compose_yaml(p / "compose.yaml")["services"]["app"][
        "volumes"]
    T.ok("container paths of main file, state and container are all covered")


def test_inherited_settings_are_respected():
    # What a service gets through `extends` is not written in its own
    # entry — only the model Compose resolves shows it
    p = project("services:\n  app:\n    extends:\n      file: base.yml\n"
                "      service: base\n    volumes:\n      - @P@/data:/data\n"
                "  plain:\n    image: alpine\n")
    model = {"services": {
        "app": {"image": "alpine", "user": "2345:2345",
                "logging": {"driver": "journald"}, "profiles": ["debug"],
                "mem_limit": "536870912", "networks": {"default": None},
                "volumes": [{"type": "bind", "source": f"{p}/data",
                             "target": "/data"}]},
        "plain": {"image": "alpine", "networks": {"default": None}}}}

    def config(cmd):
        if "--services" in cmd:
            return "plain", "", 0          # `app` only with its profile
        return json.dumps(model), "", 0

    b = offline_backend(config=config, containers=[
        labelled("proj", s, f"{p}/compose.yaml", "", str(p))
        for s in ("app", "plain")])
    b.write_override(str(p), "app", cfg(p / "data", "ro", ram=2))
    b.write_override(str(p), "plain", cfg(p / "data", "ro"))
    ov = override(p)["services"]
    assert "user" not in ov["app"] and "logging" not in ov["app"], ov["app"]
    assert ov["app"]["mem_limit"] == "2G" and "deploy" not in ov["app"]
    assert ov["plain"]["user"] == UID_GID          # nothing inherited there
    assert ov["plain"]["logging"]["driver"] == "json-file"

    b.persist_to_main(str(p), "app", cfg(p / "data", "ro", ram=3))
    app = ds.load_compose_yaml(p / "compose.yaml")["services"]["app"]
    assert app["mem_limit"] == "3G" and "deploy" not in app, app

    # the inherited profile: a plain `up` would leave the service alone
    del b._up
    ok, err = b.apply_compose(str(p))
    assert ok, err
    assert b.calls[-1][-4:] == ["up", "-d", "plain", "app"], b.calls[-1]
    T.ok("user, logging, memory limit and profile inherited via extends count")


def test_untouched_ram_limit_is_not_sent_back():
    p = project("services:\n  app:\n    image: alpine\n    volumes:\n"
                "      - @P@/docs:/docs\n      - @P@/code:/code\n",
                folders=("docs", "code"))

    def limit(doc):
        return doc["services"]["app"]["deploy"]["resources"]["limits"]["memory"]

    window_a, window_b = offline_backend(), offline_backend()
    window_a.write_override(str(p), "app", cfg(p / "docs", "ro", ram=2))
    # Window B was opened before that. It changes another folder and says
    # nothing about RAM (the control was not touched there).
    untouched = {"target_folder": str(p / "code"), "mount_mode": "masked"}
    window_b.write_override(str(p), "app", untouched)
    assert limit(override(p)) == "2G", "the limit of window A was reset"

    # "Make permanent" from that window writes the limit that is in force
    window_b.persist_to_main(str(p), "app", untouched)
    assert limit(ds.load_compose_yaml(p / "compose.yaml")) == "2G"
    # switching it off is something a window has to say
    window_a.write_override(str(p), "app", cfg(p / "docs", "ro", ram=0))
    assert limit(override(p)) is ds.RESET

    # no limit managed at all: the main file keeps what it says
    p = project("services:\n  app:\n    image: alpine\n    mem_limit: 512m\n"
                "    volumes:\n      - @P@/data:/data\n")
    b = offline_backend()
    b.persist_to_main(str(p), "app", {"target_folder": str(p / "data"),
                                      "mount_mode": "ro"})
    app = ds.load_compose_yaml(p / "compose.yaml")["services"]["app"]
    assert app["mem_limit"] == "512m" and "deploy" not in app, app
    assert "mem_limit" not in override(p)["services"]["app"]
    T.ok("a RAM limit the window did not touch stays as it is")


def test_symlinked_compose_file_stays_a_symlink():
    p = project(SIMPLE)
    real = Path(SANDBOX) / f"{p.name}-stacks"
    real.mkdir()
    (p / "compose.yaml").rename(real / "stack.yaml")
    (p / "compose.yaml").symlink_to(real / "stack.yaml")
    original = (real / "stack.yaml").read_text()
    link = os.readlink(p / "compose.yaml")
    b = offline_backend()

    # "Make permanent" writes through the link
    b.persist_to_main(str(p), "app", cfg(p / "data", "ro"))
    assert os.readlink(p / "compose.yaml") == link
    assert f"- {p}/data:/data:ro\n" in (real / "stack.yaml").read_text()
    assert (p / ds.BACKUP_NAME).read_text() == original
    assert not (p / ds.BACKUP_NAME).is_symlink()

    # a failed start: the content comes back AND it is still that link
    before = files(p)
    b._up = lambda compose_dir: (False, "boom")
    ok, err = b.run_and_apply(str(p), lambda: b.persist_to_main(
        str(p), "app", cfg(p / "data", "masked")))
    assert not ok, err
    assert (p / "compose.yaml").is_symlink()
    assert os.readlink(p / "compose.yaml") == link
    assert files(p) == before

    # same for an override of the user that is a link: set aside for the
    # change, and back as the same link when the change fails or is reset
    works = lambda compose_dir: (True, None)
    fails = b._up
    b._up = works
    ok, err = b.reset_compose(str(p))
    assert ok and not (p / "compose.override.yaml").exists(), err
    (real / "mine.yaml").write_text(
        "services:\n  app:\n    environment:\n      MINE: 1\n")
    (p / "compose.override.yaml").symlink_to(real / "mine.yaml")
    link = os.readlink(p / "compose.override.yaml")
    before = files(p)
    mask = lambda: b.write_override(str(p), "app", cfg(p / "data", "masked"))
    b._up = fails
    ok, err = b.run_and_apply(str(p), mask, override="adopt")
    assert not ok and files(p) == before, err
    assert os.readlink(p / "compose.override.yaml") == link
    b._up = works
    ok, err = b.run_and_apply(str(p), mask, override="adopt")
    assert ok and not (p / "compose.override.yaml").is_symlink(), err
    ok, err = b.reset_compose(str(p))
    assert ok and os.readlink(p / "compose.override.yaml") == link, err
    assert files(p) == before
    T.ok("a compose file that is a symlink stays one (write, undo, reset)")


# ── Third counter-review ──

def test_container_paths_belong_to_one_service():
    # Service b: data at /data-b, notes at /work. Service a gets data
    # through the tool — at /work.
    p = project("services:\n  a:\n    image: alpine\n  b:\n    image: alpine\n"
                "    volumes:\n      - @P@/data:/data-b\n"
                "      - @P@/notes:/work\n      - cache:/cache\n"
                "volumes:\n  cache:\n", folders=("notes", "other"))
    b = offline_backend()
    b.write_override(str(p), "a", cfg(p / "data", "rw", new_dest="/work"))
    # A change of data in b must not touch b's /work: that is notes there
    b.write_override(str(p), "b", cfg(p / "data", "ro"))
    ov = override(p)
    assert ov["services"]["b"]["volumes"] == [f"{p}/data:/data-b:ro"], \
        ov["services"]["b"]["volumes"]
    assert ov["services"]["a"]["volumes"] == [f"{p}/data:/work"]
    assert "mounts" not in ov["x-docker-shell"]      # no project-wide list
    assert b.resolve_dest_any(str(p), "b", str(p / "data")) == "/data-b"
    assert b.resolve_dest_any(str(p), "a", str(p / "data")) == "/work"
    st = offline_backend(_inspect([_mount(p / "data", "/data-b", rw=False),
                                   _mount(p / "notes", "/work")])).get_status(
        "cid", str(p / "data"), str(p), "b")
    assert st["dests"] == ["/data-b"] and st["mount_mode"] == "ro", st
    assert b.parent_mount_of(str(p), "b", str(p / "data" / "x")) == "/data-b"

    # A new folder is not mounted where the service has something else:
    # another folder (main file or added through the tool), a volume
    before = files(p)
    for dest, owner in (("/work", f"{p}/notes"), ("/cache", "cache")):
        expect(ValueError, lambda: b.write_override(
            str(p), "b", cfg(p / "other", "rw", new_dest=dest)),
            dest, "already in use", owner)
        expect(ValueError, lambda: b.persist_to_main(
            str(p), "b", cfg(p / "other", "rw", new_dest=dest)), dest)
    expect(ValueError, lambda: b.write_override(
        str(p), "a", cfg(p / "other", "ro", new_dest="/work")), f"{p}/data")
    assert files(p) == before
    # ... the same path is free in the service that has nothing there
    b.write_override(str(p), "a", cfg(p / "other", "ro", new_dest="/cache"))
    assert f"{p}/other:/cache:ro" in override(p)["services"]["a"]["volumes"]

    # A path that only the (stale) container still shows for this folder,
    # while the configuration has another folder there, is left alone
    b.write_override(str(p), "b", cfg(p / "data", "masked",
                                      live_dests=["/work", "/old"]))
    assert override(p)["services"]["b"]["volumes"] == [
        f"{TEMP}:/data-b:ro", f"{TEMP}:/old:ro"], override(p)["services"]["b"]

    # The list of <= 1.3 was project-wide as well: on migration the
    # service's own compose file is asked first
    p = project("services:\n  a:\n    image: alpine\n  b:\n    image: alpine\n"
                "    volumes:\n      - @P@/notes:/work\n", folders=("notes",))
    def generated():
        return {"user": UID_GID, "volumes": [f"{TEMP}:/work"],
                "logging": {"driver": "json-file",
                            "options": {"max-size": "10m", "max-file": "3"}}}

    (p / "compose.override.yaml").write_text(yaml.dump({
        "services": {"a": generated(), "b": generated()},
        "x-docker-shell": {"mounts": {f"{p}/data": "/work"}},
    }, sort_keys=False))
    state = offline_backend()._load_state(str(p))
    assert state["services"]["a"]["folders"]["/work"]["host"] == f"{p}/data"
    assert state["services"]["b"]["folders"]["/work"]["host"] == f"{p}/notes"
    T.ok("container paths are kept per service; a taken path is never reused")


def test_change_is_bound_to_the_project_of_the_window():
    p = project(SIMPLE)
    main = f"{p}/compose.yaml"
    one = labelled("one", "app", main, "", str(p))
    two = labelled("two", "app", main, "", str(p))
    b = offline_backend(containers=[one])
    del b._up
    mask = lambda: b.write_override(str(p), "app", cfg(p / "data", "masked"))
    before = files(p)

    def started():
        return [c for c in b.calls if c[:2] == ["docker", "compose"]
                and "up" in c]

    # the project the window shows is the one that runs: fine
    ok, err = b.run_and_apply(str(p), mask, project="one")
    assert ok and started()[-1][2:4] == ["-p", "one"], (err, started())
    ok, err = b.reset_compose(str(p), project="one")
    assert ok and files(p) == before, err

    # ... it was replaced by another project in the same folder
    b.containers[:] = [two]
    b.calls.clear()
    expect(ValueError, lambda: b.run_and_apply(str(p), mask, project="one"),
           "'one'", "two")
    ok, err = b.reset_compose(str(p), project="one")
    assert not ok and "'one'" in err, err
    expect(ValueError, lambda: b.remove_share(
        str(p), "app", str(p / "data"), project="one"), "'one'")
    ok, err = b.apply_compose(str(p), project="one")
    assert not ok and "'one'" in err, err
    # ... or it is gone altogether
    b.containers[:] = []
    expect(ValueError, lambda: b.run_and_apply(str(p), mask, project="one"),
           "'one'", "no project")
    assert started() == [], "another project was started"
    assert files(p) == before

    # Docker does not answer: that is not "no project runs here" — the
    # start would go out without a name and Compose would pick one
    for broken in (["docker", "inspect"], ["docker", "ps"]):
        b = offline_backend(containers=[one])
        del b._up
        run = b._run

        def failing(cmd, _run=run, _broken=broken, **kw):
            if cmd[:2] == _broken:
                return "", "daemon busy", 1
            return _run(cmd, **kw)

        b._run = failing
        for project_name in ("one", None):
            expect(ValueError, lambda: b.run_and_apply(
                str(p), lambda: b.write_override(
                    str(p), "app", cfg(p / "data", "ro")),
                project=project_name), "daemon busy")
        assert not [c for c in b.calls if "up" in c], broken
        assert files(p) == before

    # Same project, but the container the window read has been replaced
    # (another window changed the project, or it was restarted by hand):
    # what the window shows describes a container that is gone
    seen = labelled("one", "app", main, "", str(p), cid="aaaaaaaaaaaa")
    b = offline_backend(containers=[seen])
    del b._up
    change = lambda: b.write_override(str(p), "app", cfg(p / "data", "ro"))
    ok, err = b.run_and_apply(str(p), change, project="one",
                              container="aaaaaaaaaaaa")
    assert ok, err
    ok, err = b.reset_compose(str(p), project="one", container="aaaaaaaaaaaa")
    assert ok and files(p) == before, err
    b.containers[:] = [labelled("one", "app", main, "", str(p),
                                cid="bbbbbbbbbbbb")]
    b.calls.clear()
    for action in (
            lambda: b.run_and_apply(str(p), change, project="one",
                                    container="aaaaaaaaaaaa"),
            lambda: b.reset_compose(str(p), project="one",
                                    container="aaaaaaaaaaaa"),
            lambda: b.remove_share(str(p), "app", str(p / "data"),
                                   project="one", container="aaaaaaaaaaaa")):
        expect(ds.StaleViewError, action, "has been replaced")
    assert not [c for c in b.calls if "up" in c] and files(p) == before
    ok, err = b.run_and_apply(str(p), change, project="one",
                              container="bbbbbbbbbbbb")
    assert ok, err
    T.ok("a change reaches only the project the window was opened for")


def test_incomplete_undo_is_not_reported_as_done():
    p = project(SIMPLE)
    limit = {"target_folder": str(p / "data"), "mount_mode": "ro",
             "ram_limit_gb": 2}
    original = (p / "compose.yaml").read_text()
    write = ds._write_atomic
    ups = []

    def cannot_write_main(path, data, mode=None):
        if broken[0] and Path(path).name == "compose.yaml":
            raise OSError("Read-only file system")
        return write(path, data, mode=mode)

    def pretends_to_write(path, data, mode=None):
        if broken[0] and Path(path).name == "compose.yaml":
            return None                      # no error, nothing written
        return write(path, data, mode=mode)

    def change():
        b.persist_to_main(str(p), "app", limit)
        broken[0] = True                     # from here on

    try:
        for faulty in (cannot_write_main, pretends_to_write):
            (p / "compose.yaml").write_text(original)
            for name in ("compose.override.yaml", ds.BACKUP_NAME):
                if (p / name).exists():
                    (p / name).unlink()
            broken = [False]
            ds._write_atomic = faulty
            b = offline_backend()
            b._up = lambda compose_dir: ups.append(1) or (False, "start failed")
            ups.clear()

            # the start fails, and the main file cannot be put back
            ok, err = b.run_and_apply(str(p), change)
            assert not ok, faulty.__name__
            assert "start failed" in err and "could NOT be put back" in err, err
            assert str(p / "compose.yaml") in err
            assert "was restored" not in err and "were restored" not in err, err
            assert len(ups) == 1, "started again from half-restored files"
            assert "2G" in (p / "compose.yaml").read_text()   # what is true

            # the change itself fails after it wrote: both errors are told
            broken[0] = False
            (p / "compose.yaml").write_text(original)

            def failing_change():
                change()
                raise ValueError("later step failed")

            try:
                b.run_and_apply(str(p), failing_change)
                raise AssertionError("no error")
            except ds.RestoreError as e:
                assert "later step failed" in str(e), e
                assert str(p / "compose.yaml") in str(e), e
            assert len(ups) == 1
    finally:
        ds._write_atomic = write

    # with a working undo nothing of this is said
    (p / "compose.yaml").write_text(original)
    b = offline_backend()
    b._up = lambda compose_dir: (False, "start failed")
    ok, err = b.run_and_apply(
        str(p), lambda: b.persist_to_main(str(p), "app", limit))
    assert not ok and "could NOT" not in err, err
    assert (p / "compose.yaml").read_text() == original
    T.ok("an undo that did not fully work is reported, nothing is restarted")


def test_inherited_settings_are_read_at_the_time_of_the_change():
    # base.yml (extended by the service) is edited while the window is
    # open: the compose file itself does not change
    p = project("services:\n  app:\n    extends:\n      file: base.yml\n"
                "      service: base\n    volumes:\n      - @P@/data:/data\n")
    volumes_ = [{"type": "bind", "source": f"{p}/data", "target": "/data"}]
    inherited = {"mem_limit": "67108864"}

    def config(cmd):
        # what Compose would resolve: own keys of the file + `inherited`
        path = cmd[cmd.index("-f") + 1]
        own = {}
        if path != "-":
            own = (ds.load_compose_yaml(path).get("services") or {}).get(
                "app") or {}
        app = dict({"image": "alpine", "volumes": volumes_}, **inherited)
        if own.get("mem_limit") is ds.RESET:
            del app["mem_limit"]
        elif "mem_limit" in own:
            app["mem_limit"] = {"1G": str(ds.GIB)}[own["mem_limit"]]
        return json.dumps({"services": {"app": app}}), "", 0

    b = offline_backend(_inspect([_mount(p / "data", "/data")]), config=config)
    assert b.get_status("cid", str(p / "data"), str(p), "app")   # window opens
    assert "user" not in b._effective_services(str(p))["app"]    # as read then
    inherited.update(user="2345:2345", logging={"driver": "journald"})
    b.write_override(str(p), "app", {"target_folder": str(p / "data"),
                                     "mount_mode": "masked"})
    app = override(p)["services"]["app"]
    assert "user" not in app and "logging" not in app, app
    # ... and the status is not read from the earlier look either
    st = b.get_status("cid", str(p / "data"), str(p), "app")
    assert st["dests"] == ["/data"], st
    inherited["volumes"] = volumes_ + [
        {"type": "bind", "source": f"{p}/data", "target": "/more"}]
    st = b.get_status("cid", str(p / "data"), str(p), "app")
    assert st["dests"] == ["/data", "/more"], st
    del inherited["volumes"]

    # "No limit" made permanent: the inherited limit is switched off in
    # the main file — in the override it would be back after a reset
    b.persist_to_main(str(p), "app", {"target_folder": str(p / "data"),
                                      "mount_mode": "ro", "ram_limit_gb": 0})
    main_app = ds.load_compose_yaml(p / "compose.yaml")["services"]["app"]
    assert main_app["mem_limit"] is ds.RESET, main_app
    assert "mem_limit: !reset" in (p / "compose.yaml").read_text()
    assert "mem_limit" not in override(p)["services"]["app"]
    ok, err = b.reset_compose(str(p))
    assert ok, err
    assert ds.load_compose_yaml(p / "compose.yaml")["services"]["app"][
        "mem_limit"] is ds.RESET
    # a limit set later replaces the switch
    b.persist_to_main(str(p), "app", {"target_folder": str(p / "data"),
                                      "mount_mode": "ro", "ram_limit_gb": 1})
    main_app = ds.load_compose_yaml(p / "compose.yaml")["services"]["app"]
    assert main_app["mem_limit"] == "1G" and "deploy" not in main_app, main_app
    T.ok("extends: read afresh for every change; 'no limit' survives a reset")


def main():
    try:
        tests = [obj for name, obj in list(globals().items())
                 if name.startswith("test_") and callable(obj)]
        for test in tests:
            test()
        print(f"\nALL {T.passed} UNIT TESTS PASSED")
        return 0
    finally:
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
