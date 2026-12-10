#!/usr/bin/env python3
"""Unit tests for the Docker-Shell backend — no Docker, no GUI needed.

Everything here works on files in a temp directory; the docker CLI is
replaced by a fake that reports "not installed", so the backend falls back
to reading the compose file itself and skips the Compose validation.
(tests/test_e2e.py covers the same features against a real container.)

Run:  python3 tests/test_unit.py
"""

import ast
import json
import re
import sys
from pathlib import Path

from _common import REPO, SANDBOX, Counter, cleanup, load_app

ds = load_app()
import yaml  # noqa: E402

T = Counter()
TEMP = ds.TEMP_LEER
_n = 0


def offline_backend(inspect=None):
    """Backend without Docker. `inspect` (dict) is what `docker inspect`
    returns for any container id."""
    b = ds.DockerBackend()

    def fake_run(cmd, timeout=30, cwd=None):
        if inspect is not None and cmd[:2] == ["docker", "inspect"]:
            return json.dumps([inspect]), "", 0
        return "", "docker not found", -2

    b._run = fake_run
    b.apply_compose = lambda compose_dir: (True, None)
    return b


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
            "user": "1000:1000",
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


def test_legacy_network_edit_is_undone():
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

    # nothing else changed -> the untouched original comes back
    p = legacy_project()
    b = offline_backend()
    b.set_network(str(p), enable_network=True, service_name="app")
    assert (p / "compose.yaml").read_text() == original
    assert not (p / ".docker_shell_compose_bak").exists()

    # same through "Reset project"
    p = legacy_project()
    ok, err = offline_backend().reset_compose(str(p))
    assert ok, err
    assert (p / "compose.yaml").read_text() == original

    # the file was edited since -> only the tool's own entry is removed
    p = legacy_project()
    with open(p / "compose.yaml", "a") as f:
        f.write("  extra:\n    image: alpine\n")
    offline_backend().reset_compose(str(p))
    main = ds.load_compose_yaml(p / "compose.yaml")
    assert "network_mode" not in main["services"]["app"]
    assert main["services"]["db"]["network_mode"] == "none"   # the user's own
    assert "extra" in main["services"]
    assert (p / ".docker_shell_compose_bak").exists()
    T.ok("network isolation written by v1.3 is undone precisely")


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
    b.write_override(str(p), "app",
                     cfg(p / "data", "masked", new_dest=st["live_dest"]))
    assert volumes(p) == [f"{TEMP}:/media:ro"], volumes(p)
    # ... and the folder stays resolvable while it is hidden
    b = offline_backend(_inspect([_mount(TEMP, "/media", rw=False)]))
    st = b.get_status("cid", str(p / "data"), str(p), "app")
    assert st["mount_mode"] == "masked" and st["live_dest"] is None, st
    T.ok("a mount the compose file cannot explain is masked where it lives")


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
