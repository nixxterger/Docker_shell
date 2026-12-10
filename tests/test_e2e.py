#!/usr/bin/env python3
"""End-to-end backend tests for Docker-Shell.

Requires a working Docker + Compose v2 installation; spins up throwaway
alpine containers in a temp directory, drives the backend through every
feature and checks the result INSIDE the container. Everything is torn
down afterwards. No GUI is started (customtkinter/tkinter are stubbed out).

Run:  python3 tests/test_e2e.py
"""

import json
import os
import shutil
import sys
from pathlib import Path

import yaml

from _common import (Counter, cleanup, compose, load_app, project_dir,
                     remove_project, sh, skip)

ds = load_app()
T = Counter()

proj = project_dir("e2e")      # unique per run, and so is the project name
SIDE = []                      # (compose command, directory) of extra projects
data = proj / "testdata"       # /data in testsvc, /data2 in svc2
docs = proj / "documents"      # /documents — a second folder of testsvc
media = proj / "media"         # /media, compose source uses ${MEDIA_DIR}
neu = proj / "newfolder"       # not mounted anywhere

# compose.yaml (spec name, exercises the compose-file-variant support).
# The odd values (on, "01234", 22:22) are the ones a YAML 1.1 round trip
# would change; svc2 brings its own networks: and mem_limit.
ORIG = f"""# Docker-Shell test project
services:
  testsvc:
    image: alpine:latest
    command: sleep 3600
    stop_signal: SIGKILL
    environment:
      DEBUG: on
      ZIP: "01234"
    labels:
      ds.test.port: 22:22
    volumes:
      - {data}:/data
      - {docs}:/documents
      - ${{MEDIA_DIR}}/media:/media
      - dbdata:/var/lib/db
  svc2:
    image: alpine:latest
    command: sleep 3600
    stop_signal: SIGKILL
    mem_limit: 512m
    networks: [backend]
    volumes:
      - {data}:/data2
networks:
  backend:
volumes:
  dbdata:
"""

b = ds.DockerBackend()


def make_tree():
    for d in (data / "sub1", data / "sub2", docs, media, neu):
        d.mkdir(parents=True, exist_ok=True)
    (data / "file.txt").write_text("secret")
    (data / "sub1" / "a.txt").write_text("sub1-content")
    (docs / "doc.txt").write_text("doc-content")
    (media / "m.txt").write_text("media-content")
    (neu / "new.txt").write_text("new-content")
    (proj / ".env").write_text(
        f"MEDIA_DIR={proj}\nDOCS_DEST=/documents\nHOLIDAY=August\n")


def up():
    okup, err = b.apply_compose(str(proj))
    assert okup, err


def fresh():
    """Back to the original project: no override, no backups."""
    make_tree()
    (proj / "compose.yaml").write_text(ORIG)
    for name in ds.OVERRIDE_NAMES + (ds.BACKUP_NAME, ds.LEGACY_BACKUP_NAME,
                                     ds.OVERRIDE_BACKUP_NAME):
        if (proj / name).exists():
            (proj / name).unlink()
    up()


def files(directory=None):
    """Every file in the project directory with its content."""
    return {f.name: f.read_bytes() for f in sorted((directory or proj).iterdir())
            if f.is_file()}


SLEEPER = ("    image: alpine:latest\n    command: sleep 3600\n"
           "    stop_signal: SIGKILL\n")


def side_project(kind, text, *options):
    """A second project in a folder of its own, under its own name (and
    with the options it is started with, e.g. a profile). Returns the
    folder, its shared folder and the compose command line."""
    side = project_dir(kind)
    shared = side / "shared"
    shared.mkdir(parents=True)
    (shared / "s.txt").write_text("shared-content")
    (side / "compose.yaml").write_text(text.replace("@S@", str(side)))
    start = ["docker", "compose", "-p", side.name, *options]
    SIDE.append((start, side))
    return side, shared, start


def side_ctr(side, shared, service="app"):
    found = [c for c in b.scan_containers(str(shared))
             if c["compose_dir"] == str(side) and c["service_name"] == service]
    assert found, f"{service} of {side.name} is not running"
    return found[0]


def refused(action, *needles):
    """The action must be refused with a ValueError naming the needles."""
    try:
        action()
    except ValueError as e:
        for needle in needles:
            assert needle in str(e), f"{needle!r} missing in: {e}"
        return
    raise AssertionError("was not refused")


def get_ctr(folder, service="testsvc"):
    ctrs = [c for c in b.scan_containers(str(folder))
            if not c["warning"] and c["compose_dir"] == str(proj)
            and c["service_name"] == service]
    assert ctrs, f"container for {folder} ({service}) not found"
    return ctrs[0]


def apply(folder, mode, service="testsvc", ram=0, **extra):
    """What the OK button does; returns the (recreated) container."""
    config = dict({"target_folder": str(folder), "mount_mode": mode,
                   "ram_limit_gb": ram}, **extra)
    okup, err = b.run_and_apply(
        str(proj), lambda: b.write_override(str(proj), service, config))
    assert okup, err
    return get_ctr(folder, service)


def persist(folder, mode, service="testsvc", ram=0):
    """What the "Make permanent" button does."""
    config = {"target_folder": str(folder), "mount_mode": mode,
              "ram_limit_gb": ram}
    okup, err = b.run_and_apply(
        str(proj), lambda: b.persist_to_main(str(proj), service, config))
    assert okup, err
    return get_ctr(folder, service)


def status(folder, ctr):
    return b.get_status(ctr["id"], str(folder),
                        ctr["compose_dir"], ctr["service_name"])


def exec_in(ctr, cmd):
    r = sh(["docker", "exec", ctr["id"]] + cmd)
    return r.returncode, r.stdout.strip()


def inspect(ctr, fmt):
    return sh(["docker", "inspect", "--format", fmt, ctr["id"]]).stdout.strip()


def override():
    return ds.load_compose_yaml(proj / "compose.override.yaml")


# ── Scenarios ────────────────────────────────────────────────────

def s_resolution():
    fresh()
    assert ds.find_compose_file(proj).name == "compose.yaml"
    assert b.resolve_container_dest(str(proj), "testsvc", str(data)) == "/data"
    assert b.resolve_container_dest(
        str(proj), "testsvc", str(data / "sub1")) == "/data/sub1"
    # a ${VARIABLE} in the volume source is resolved like Compose does
    assert b.resolve_container_dest(str(proj), "testsvc", str(media)) == "/media"
    assert b.resolve_container_dest(str(proj), "svc2", str(data)) == "/data2"
    assert get_ctr(media)["new_mount"] is False
    assert get_ctr(neu)["new_mount"] is True
    T.ok("compose.yaml found, container paths resolved (incl. ${VAR} source)")


def s_modes():
    fresh()
    ctr = get_ctr(data)
    st = status(data, ctr)
    assert st["mount_mode"] == "rw" and not st["mounts"][0]["masked"], st
    assert exec_in(ctr, ["cat", "/data/file.txt"]) == (0, "secret")
    T.ok("initial RW state")

    ctr = apply(data, "masked")   # new ID after recreate
    st = status(data, ctr)
    assert st["mount_mode"] == "masked" and st["mounts"][0]["masked"], st
    assert exec_in(ctr, ["ls", "-A", "/data"]) == (0, "")
    assert (ds.override_path_for(proj / "compose.yaml")
            == proj / "compose.override.yaml")
    assert (proj / "compose.override.yaml").exists()
    T.ok("mask (data hidden, status detected, override name matches base)")

    # the mask must not be a writable channel into a folder shared by all
    assert exec_in(ctr, ["touch", "/data/evil.txt"])[0] != 0
    assert os.listdir(ds.TEMP_LEER) == [], os.listdir(ds.TEMP_LEER)
    T.ok("mask is read-only, the sacrificial folder stays empty")

    ctr = apply(data, "rw")   # the core regression case of v1.0
    st = status(data, ctr)
    assert st["mount_mode"] == "rw" and not st["mounts"][0]["masked"], st
    assert exec_in(ctr, ["cat", "/data/file.txt"]) == (0, "secret")
    T.ok("masked -> RW switch")

    ctr = apply(data, "ro")
    assert status(data, ctr)["mount_mode"] == "ro"
    assert exec_in(ctr, ["touch", "/data/x"])[0] != 0
    T.ok("read-only blocks writes")

    ctr = apply(data, "main_only")
    st = status(data, ctr)
    main_m = [m for m in st["mounts"] if m["dest"] == "/data"][0]
    subs = [m for m in st["mounts"] if m["masked"]]
    assert st["mount_mode"] == "main_only", st
    assert main_m["mode"] == "ro" and len(subs) == 2, st
    assert exec_in(ctr, ["ls", "-A", "/data/sub1"]) == (0, "")
    assert "file.txt" in exec_in(ctr, ["ls", "/data"])[1]
    T.ok("main folder only (RO + subdirs masked)")


def s_other_folders_and_services():
    fresh()
    ctr = apply(docs, "masked")
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, "")
    ctr = apply(data, "ro")                       # a DIFFERENT folder
    assert exec_in(ctr, ["touch", "/data/x"])[0] != 0
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, ""), \
        "mask of the first folder was lost"
    assert status(docs, ctr)["mount_mode"] == "masked"
    T.ok("second folder in the same container: first mask stays")

    apply(data, "rw", service="svc2", ram=1)      # a DIFFERENT service
    ctr = get_ctr(docs)
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, "")
    assert exec_in(ctr, ["touch", "/data/x"])[0] != 0
    assert set(override()["services"]) == {"testsvc", "svc2"}
    T.ok("second service in the project: first service's settings stay")

    # volumes the tool does not manage are left to the main compose file
    assert inspect(ctr, '{{range .Mounts}}{{if eq .Destination "/var/lib/db"}}'
                        '{{.Type}}{{end}}{{end}}') == "volume"
    assert not any("/var/lib/db" in v
                   for v in override()["services"]["testsvc"]["volumes"])
    T.ok("named volume stays a named volume")


def s_hidden_subfolder():
    fresh()
    ctr = apply(data / "sub1", "masked")
    assert exec_in(ctr, ["ls", "-A", "/data/sub1"]) == (0, "")
    st = status(data, get_ctr(data))
    assert st["mount_mode"] == "rw" and st["hidden_subfolders"] == 1, st
    assert status(data / "sub1", ctr)["mount_mode"] == "masked"

    ctr = apply(data, "rw", ram=1)                # OK on the parent folder
    assert exec_in(ctr, ["ls", "-A", "/data/sub1"]) == (0, ""), \
        "OK on the parent folder unmasked the subfolder"
    T.ok("individually hidden subfolder: parent shows RW, mask survives OK")

    ctr = apply(data, "ro", reset_subtree=True)   # the Unmask button
    assert exec_in(ctr, ["cat", "/data/sub1/a.txt"]) == (0, "sub1-content")
    assert status(data, ctr)["hidden_subfolders"] == 0
    T.ok("unmask lifts hidden subfolders as well")


def s_rejected_configuration():
    fresh()
    apply(docs, "masked")
    before = (proj / "compose.override.yaml").read_text()

    # A container path that is not absolute never reaches the override ...
    bad = "relative/path"
    try:
        b.write_override(str(proj), "testsvc", {
            "target_folder": str(neu), "mount_mode": "rw",
            "ram_limit_gb": 0, "new_dest": bad})
        raise AssertionError(f"container path {bad!r} was accepted")
    except ValueError as e:
        assert bad in str(e), e
    assert (proj / "compose.override.yaml").read_text() == before

    # ... and whatever Compose itself rejects leaves the file as it was
    render = b._render_volumes
    broken = f"{data}:/data:c:d:e"                # "too many colons"
    b._render_volumes = lambda *a, **k: render(*a, **k) + [broken]
    try:
        b.write_override(str(proj), "testsvc", {
            "target_folder": str(data), "mount_mode": "ro", "ram_limit_gb": 0})
        raise AssertionError("Compose did not reject the broken override")
    except ValueError as e:
        assert "Compose rejects" in str(e) and broken in str(e), e
    finally:
        b._render_volumes = render
    assert (proj / "compose.override.yaml").read_text() == before
    assert not list(proj.glob(".docker_shell_candidate_*"))
    up()
    assert exec_in(get_ctr(docs), ["ls", "-A", "/documents"]) == (0, "")
    T.ok("a rejected configuration leaves the override untouched")


def s_new_folder():
    fresh()
    assert get_ctr(neu)["new_mount"] is True
    ctr = apply(neu, "rw")
    assert exec_in(ctr, ["cat", f"{neu}/new.txt"]) == (0, "new-content")
    st = status(neu, ctr)
    assert st["mount_mode"] == "rw" and not st["mounts"][0]["masked"], st
    T.ok("new folder added at host path")

    ctr = apply(neu, "masked")   # host-path mapping stays stable
    assert exec_in(ctr, ["ls", "-A", str(neu)]) == (0, "")
    assert get_ctr(neu)["new_mount"] is False
    ctr = apply(neu, "rw")
    assert exec_in(ctr, ["cat", f"{neu}/new.txt"]) == (0, "new-content")
    T.ok("new folder mask -> unmask")


def s_variable_source():
    fresh()
    ctr = get_ctr(media)
    assert status(media, ctr)["mount_mode"] == "rw"
    ctr = apply(media, "masked")
    assert exec_in(ctr, ["ls", "-A", "/media"]) == (0, ""), \
        "folder behind a ${VAR} source is still visible"
    assert status(media, ctr)["mount_mode"] == "masked"
    ctr = apply(media, "rw")
    assert exec_in(ctr, ["cat", "/media/m.txt"]) == (0, "media-content")
    T.ok("folder mounted via ${VAR} source is really hidden")


def s_network():
    fresh()
    main_before = (proj / "compose.yaml").read_text()
    b.set_network(str(proj), enable_network=False, service_name="testsvc")
    up()
    assert status(data, get_ctr(data))["is_isolated"]
    ctr2 = get_ctr(data, service="svc2")          # declares networks:
    assert status(data, ctr2)["is_isolated"]
    assert (proj / "compose.yaml").read_text() == main_before
    assert not b._backup_path(str(proj)).exists()

    b.set_network(str(proj), enable_network=True, service_name="testsvc")
    up()
    assert not status(data, get_ctr(data))["is_isolated"]
    ctr2 = get_ctr(data, service="svc2")
    nets = json.loads(inspect(ctr2, "{{json .NetworkSettings.Networks}}"))
    assert any(n.endswith("_backend") for n in nets), nets   # its own again
    assert (proj / "compose.yaml").read_text() == main_before
    T.ok("network isolation on/off (override only, networks: restored)")

    ds._CFG["network_scope"] = "service"
    try:
        b.set_network(str(proj), enable_network=False, service_name="testsvc")
        up()
        assert status(data, get_ctr(data))["is_isolated"]
        ctr2 = get_ctr(data, service="svc2")
        assert not status(data, ctr2)["is_isolated"], \
            "svc2 was isolated despite service scope"
        # the OK button carries the switch along with the folder settings
        ctr = apply(data, "ro", enable_network=True)
        assert not status(data, ctr)["is_isolated"]
    finally:
        ds._CFG.pop("network_scope")
    T.ok("network scope 'selected service only'")


def s_ram():
    fresh()
    ctr = apply(data, "rw", ram=2)
    st = status(data, ctr)
    assert st["memory_gb"] == 2 and st["memory_bytes"] == 2 * ds.GIB, st
    T.ok("RAM limit 2 GB")

    # svc2 has mem_limit: 512m in the main compose file
    ctr2 = get_ctr(data, service="svc2")
    assert status(data, ctr2)["memory_bytes"] == 512 * ds.MIB
    ctr2 = apply(data, "rw", service="svc2", ram=1,
                 ram_limit_bytes=512 * ds.MIB)    # OK without touching it
    assert status(data, ctr2)["memory_bytes"] == 512 * ds.MIB
    ctr2 = apply(data, "rw", service="svc2", ram=3)
    assert status(data, ctr2)["memory_bytes"] == 3 * ds.GIB
    ctr2 = apply(data, "rw", service="svc2", ram=0)
    assert status(data, ctr2)["memory_bytes"] == 0
    T.ok("RAM limit next to mem_limit: keep, change, switch off")

    ov = override()
    svc = ov["services"]["testsvc"]
    assert svc["user"] == b.uid_gid
    assert svc["logging"]["driver"] == "json-file"
    assert "log_driver" not in svc
    assert ov["x-docker-shell"]["version"] == ds.STATE_VERSION
    T.ok("override content (user, logging, state)")


def s_reset_and_inherited():
    fresh()
    apply(data, "masked", ram=1)
    okup, err = b.reset_compose(str(proj))
    assert okup, err
    assert not (proj / "compose.override.yaml").exists()
    ctr = get_ctr(data)
    assert exec_in(ctr, ["cat", "/data/file.txt"]) == (0, "secret")
    T.ok("reset (override deleted, original state back)")

    # inherited rights: subfolder of a mounted volume has no own mount,
    # but must NOT report "not mounted" (banner bug)
    st = status(data / "sub1", ctr)
    assert st["mounts"], "subfolder wrongly reported as not mounted"
    assert st["inherited"] is True and st["mount_mode"] == "rw", st
    assert st["mounts"][0]["inherited"] is True
    assert st["mounts"][0]["masked"] is False
    T.ok("inherited rights via parent mount (no false banner)")


def s_preset_naming():
    fresh()
    # preset naming for added folders: the folder's entry in the state
    # keeps the container path resolvable across mask/unmask
    ds._CFG["add_new_mode"] = "preset"
    ds._CFG["add_new_preset"] = "/mnt/{name}"
    try:
        assert get_ctr(neu)["new_mount"] is True
        ctr = apply(neu, "rw")
        assert exec_in(ctr, ["cat", "/mnt/newfolder/new.txt"]) == (0, "new-content")
        kept = override()["x-docker-shell"]["services"]["testsvc"]["folders"]
        assert kept["/mnt/newfolder"]["host"] == str(neu), kept
        ctr = apply(neu, "masked")   # must still be resolvable while masked
        st = status(neu, ctr)
        assert st["mount_mode"] == "masked" and st["dest"] == "/mnt/newfolder", st
        ctr = apply(neu, "rw")
        assert exec_in(ctr, ["cat", "/mnt/newfolder/new.txt"]) == (0, "new-content")
        okup, err = b.remove_share(str(proj), "testsvc", str(neu))
        assert okup, err
        kept = (override()["x-docker-shell"]["services"]["testsvc"]
                .get("folders") or {})
        assert "/mnt/newfolder" not in kept, kept
        assert exec_in(get_ctr(neu), ["ls", "/mnt/newfolder"])[0] != 0
    finally:
        ds._CFG.pop("add_new_mode")
        ds._CFG.pop("add_new_preset")
    T.ok("preset naming + mapping (mask-stable, cleaned on remove)")


def s_make_permanent():
    fresh()
    ctr = get_ctr(data)
    env_before = (exec_in(ctr, ["printenv", "DEBUG"]),
                  exec_in(ctr, ["printenv", "ZIP"]),
                  inspect(ctr, '{{index .Config.Labels "ds.test.port"}}'))

    persist(data, "ro", ram=1)
    main_c = ds.load_compose_yaml(proj / "compose.yaml")
    vols = main_c["services"]["testsvc"]["volumes"]
    assert f"{data}:/data:ro" in vols, vols
    assert main_c["services"]["testsvc"]["deploy"]["resources"]["limits"][
        "memory"] == "1G"

    okup, err = b.reset_compose(str(proj))        # deletes the override
    assert okup, err
    ctr = get_ctr(data)
    assert exec_in(ctr, ["touch", "/data/y"])[0] != 0, \
        "persisted RO did not survive the reset"
    assert status(data, ctr)["memory_bytes"] == ds.GIB
    T.ok("make permanent (RO + RAM survive override deletion and reset)")

    # rewriting the main compose file must not change any other value
    env_after = (exec_in(ctr, ["printenv", "DEBUG"]),
                 exec_in(ctr, ["printenv", "ZIP"]),
                 inspect(ctr, '{{index .Config.Labels "ds.test.port"}}'))
    assert env_after == env_before, (env_before, env_after)
    assert env_after[1] == (0, "01234") and env_after[2] == "22:22", env_after
    assert exec_in(ctr, ["cat", "/media/m.txt"]) == (0, "media-content")
    T.ok("main compose rewrite keeps on/01234/22:22 and ${VAR} intact")


def s_permanently_hidden():
    fresh()
    persist(docs, "masked")
    okup, err = b.reset_compose(str(proj))
    assert okup, err
    ctr = get_ctr(docs)
    assert ctr["new_mount"] is False
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, "")
    assert status(docs, ctr)["mount_mode"] == "masked"

    ctr = apply(docs, "rw")                       # show it again
    assert exec_in(ctr, ["cat", "/documents/doc.txt"]) == (0, "doc-content"), \
        "permanently hidden folder did not come back at its own path"
    assert status(docs, ctr)["dest"] == "/documents"
    T.ok("make permanent + hidden: stays hidden, can be shown again")


def s_orphaned_masks():
    fresh()
    # main_only creates sub-masks; deleting a subfolder on the host must
    # be detected and cleanly removable
    apply(data, "main_only")
    shutil.rmtree(data / "sub2")
    orphans = b.find_orphaned_masks(str(proj), "testsvc")
    assert orphans == [("/data/sub2", str(data / "sub2"))], orphans
    assert b.remove_orphaned_masks(str(proj), "testsvc") == 1
    assert b.find_orphaned_masks(str(proj), "testsvc") == []
    up()
    ctr = get_ctr(data)
    st = status(data, ctr)
    assert len([m for m in st["mounts"] if m["masked"]]) == 1, st  # sub1 stays
    assert st["mount_mode"] == "main_only"
    T.ok("orphaned mask detected + removed (host subfolder deleted)")


def s_remove_share():
    fresh()
    # a subfolder has no share of its own: refused, access unchanged
    try:
        b.remove_share(str(proj), "testsvc", str(data / "sub1"))
        raise AssertionError("remove_share accepted an inherited subfolder")
    except ValueError:
        pass
    assert exec_in(get_ctr(data), ["cat", "/data/sub1/a.txt"]) == (0, "sub1-content")
    T.ok("remove share is refused for a folder inside a parent mount")

    apply(data, "main_only")
    okup, err = b.remove_share(str(proj), "testsvc", str(data))
    assert okup, err
    main_c = ds.load_compose_yaml(proj / "compose.yaml")
    vols = main_c["services"]["testsvc"].get("volumes") or []
    assert not any(":/data" in str(v) for v in vols), vols
    assert len(vols) == 3, vols                   # the other shares stay
    ctr = get_ctr(data)  # still listed (new_mount=True now)
    assert ctr["new_mount"] is True
    assert exec_in(ctr, ["ls", "/data"])[0] != 0, "/data still exists!"
    assert exec_in(ctr, ["cat", "/documents/doc.txt"]) == (0, "doc-content")
    assert b._backup_path(str(proj)).read_text() == ORIG
    T.ok("remove share (gone from main+override, access revoked)")


# ── Scenarios from the counter-review of 1.4.0 ───────────────────

def s_override_name():
    fresh()
    # compose.yaml + compose.override.yml is a pair Compose accepts: the
    # override it loads must be the one the tool writes
    apply(data, "masked")
    (proj / "compose.override.yaml").rename(proj / "compose.override.yml")
    ctr = apply(docs, "masked")
    assert not (proj / "compose.override.yaml").exists()
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, ""), \
        "the folder is still visible: the change went into another file"
    assert exec_in(ctr, ["ls", "-A", "/data"]) == (0, "")
    okup, err = b.reset_compose(str(proj))
    assert okup and not ds.find_override_files(proj), err
    T.ok("compose.yaml + compose.override.yml: the active override is used")

    # the user's own override under that name: set aside with all its
    # settings still listed in the file, and back in force after the reset
    own = "services:\n  testsvc:\n    environment:\n      MINE: kept\n"
    (proj / "compose.override.yml").write_text(own)
    up()
    assert exec_in(get_ctr(data), ["printenv", "MINE"]) == (0, "kept")
    try:
        b.write_override(str(proj), "testsvc", {
            "target_folder": str(data), "mount_mode": "masked", "ram_limit_gb": 0})
        raise AssertionError("the user's override was overwritten")
    except ds.ForeignOverrideError as e:
        assert e.path == proj / "compose.override.yml"
    okup, err = b.run_and_apply(
        str(proj), lambda: b.write_override(str(proj), "testsvc", {
            "target_folder": str(data), "mount_mode": "masked",
            "ram_limit_gb": 0}), override="adopt")
    assert okup, err
    assert exec_in(get_ctr(data), ["ls", "-A", "/data"]) == (0, "")
    okup, err = b.reset_compose(str(proj))
    assert okup, err
    assert (proj / "compose.override.yml").read_text() == own
    ctr = get_ctr(data)
    assert exec_in(ctr, ["printenv", "MINE"]) == (0, "kept")
    assert exec_in(ctr, ["cat", "/data/file.txt"]) == (0, "secret")
    T.ok("own override under the other name: set aside, restored by reset")


def s_project_as_started():
    # A project that was started with its own name, an env file and a
    # profile. A bare `docker compose up -d` in its folder would start a
    # SECOND project, without the variable, and leave the profile service
    # alone.
    side = project_dir("side")
    name = "dstest-custom-" + side.name.rsplit("-", 1)[1]
    shared = side / "shared"
    shared.mkdir(parents=True)
    (shared / "s.txt").write_text("shared-content")
    (side / "alt.env").write_text(f"SIDE_DIR={side}\n")
    service = ("    image: alpine:latest\n    command: sleep 3600\n"
               "    stop_signal: SIGKILL\n    volumes:\n"
               "      - ${SIDE_DIR}/shared:/shared\n")
    (side / "compose.yaml").write_text(
        "services:\n  main:\n" + service
        + "  dbg:\n    profiles: [debug]\n" + service)
    start = ["docker", "compose", "-p", name, "--env-file", "alt.env",
             "--profile", "debug"]
    SIDE.append((start, side))
    r = sh(start + ["up", "-d"], cwd=side)
    assert r.returncode == 0, r.stderr

    def ctr(svc):
        found = [c for c in b.scan_containers(str(shared))
                 if c["compose_dir"] == str(side) and c["service_name"] == svc]
        assert found, f"{svc} is not running"
        return found[0]

    def projects():
        out = sh(["docker", "ps", "-a", "--filter",
                  f"label=com.docker.compose.project.working_dir={side}",
                  "--format", '{{.Label "com.docker.compose.project"}}']).stdout
        return set(out.split())

    assert ctr("main")["new_mount"] is False      # ${SIDE_DIR} from alt.env
    for svc in ("main", "dbg"):
        okup, err = b.run_and_apply(
            str(side), lambda: b.write_override(str(side), svc, {
                "target_folder": str(shared), "mount_mode": "masked",
                "ram_limit_gb": 0}))
        assert okup, err
        assert exec_in(ctr(svc), ["ls", "-A", "/shared"]) == (0, ""), svc
        st = b.get_status(ctr(svc)["id"], str(shared), str(side), svc)
        assert st["mount_mode"] == "masked", st
    assert projects() == {name}, projects()
    T.ok("project name, env file and profile of the running project are kept")

    okup, err = b.reset_compose(str(side))
    assert okup, err
    for svc in ("main", "dbg"):
        assert exec_in(ctr(svc), ["cat", "/shared/s.txt"]) == (0, "shared-content")
    assert projects() == {name}, projects()
    T.ok("reset of such a project brings every service back")

    # The env file the project was started with is gone: without it
    # ${SIDE_DIR} is empty and Compose would read another project
    (side / "alt.env").rename(side / "alt.env.away")
    before = files(side)
    try:
        refused(lambda: b.run_and_apply(
            str(side), lambda: b.write_override(str(side), "main", {
                "target_folder": str(shared), "mount_mode": "masked"})),
            "no longer exists", str(side / "alt.env"))
        assert files(side) == before
        assert exec_in(ctr("main"), ["cat", "/shared/s.txt"]) == (
            0, "shared-content")
    finally:
        (side / "alt.env.away").rename(side / "alt.env")
    T.ok("a missing env file of the running project stops the change")


def s_two_mount_points():
    fresh()
    (proj / "compose.yaml").write_text(ORIG.replace(
        f"      - {docs}:/documents\n",
        f"      - {docs}:/documents\n      - {docs}:/mirror:ro\n"))
    up()
    ctr = get_ctr(docs)
    st = status(docs, ctr)
    assert st["dests"] == ["/documents", "/mirror"] and st["mount_points"] == 2, st
    assert st["mount_mode"] == "rw", st

    ctr = apply(docs, "masked")
    for path in ("/documents", "/mirror"):
        assert exec_in(ctr, ["ls", "-A", path]) == (0, ""), \
            f"the folder is still visible at {path}"
    assert status(docs, ctr)["mount_mode"] == "masked"

    ctr = apply(docs, "ro")
    for path in ("/documents", "/mirror"):
        assert exec_in(ctr, ["cat", f"{path}/doc.txt"]) == (0, "doc-content")
        assert exec_in(ctr, ["touch", f"{path}/x"])[0] != 0
    T.ok("a folder mounted at two container paths is hidden at both")

    okup, err = b.remove_share(str(proj), "testsvc", str(docs))
    assert okup, err
    ctr = get_ctr(docs)
    assert ctr["new_mount"] is True
    for path in ("/documents", "/mirror"):
        assert exec_in(ctr, ["ls", path])[0] != 0, f"{path} is still mounted"
    T.ok("remove share takes both mounts away")


def s_remove_share_resolved():
    fresh()
    # the container path comes from a variable, the sources are relative,
    # and a subfolder has a mount of its own elsewhere
    (docs / "inner").mkdir(exist_ok=True)
    (proj / "compose.yaml").write_text(ORIG.replace(
        f"      - {docs}:/documents\n",
        "      - ./documents:${DOCS_DEST}\n"
        "      - ./documents/inner:/inner:ro\n"))
    up()
    ctr = get_ctr(docs)
    assert ctr["new_mount"] is False
    assert exec_in(ctr, ["cat", "/documents/doc.txt"]) == (0, "doc-content")
    assert exec_in(ctr, ["ls", "/inner"])[0] == 0

    okup, err = b.remove_share(str(proj), "testsvc", str(docs))
    assert okup, err
    ctr = get_ctr(docs)
    for path in ("/documents", "/inner"):
        assert exec_in(ctr, ["ls", path])[0] != 0, f"{path} is still mounted"
    text = (proj / "compose.yaml").read_text()
    assert "documents" not in text, text
    assert "${MEDIA_DIR}/media:/media" in text         # others stay verbatim
    assert exec_in(ctr, ["cat", "/media/m.txt"]) == (0, "media-content")
    T.ok("remove share with ${VAR} target and relative sources: access gone")


def s_failed_start_is_rolled_back():
    fresh()
    apply(data, "ro", ram=1)
    before = files()
    # A mask below a read-only mount whose folder does not exist: Compose
    # accepts the files, but the container cannot be started with them.
    ghost = {"target_folder": str(data / "ghost"), "mount_mode": "masked",
             "ram_limit_gb": 1}
    okup, err = b.run_and_apply(
        str(proj), lambda: b.write_override(str(proj), "testsvc", ghost))
    assert not okup and "previous configuration was restored" in err, err
    assert files() == before, "the failed change is still in the files"
    ctr = get_ctr(data)
    assert exec_in(ctr, ["cat", "/data/file.txt"]) == (0, "secret")
    assert exec_in(ctr, ["touch", "/data/x"])[0] != 0   # still read-only

    # the same for "Make permanent": main file and override come back
    okup, err = b.run_and_apply(
        str(proj), lambda: b.persist_to_main(str(proj), "testsvc", ghost))
    assert not okup, "the container started with a mask it cannot mount"
    assert files() == before
    assert exec_in(get_ctr(data), ["cat", "/data/file.txt"]) == (0, "secret")
    T.ok("a change the container cannot start with is undone completely")


def s_legacy_permanent_mask():
    fresh()
    # What v1.3 left behind after "Make permanent" + hidden: a WRITABLE
    # mask instead of the folder in the main file, the original as backup —
    # and an override in its old format with a writable mask as well.
    (proj / ds.LEGACY_BACKUP_NAME).write_text(ORIG)
    (proj / "compose.yaml").write_text(ORIG.replace(
        f"      - {docs}:/documents\n", f"      - {ds.TEMP_LEER}:/documents\n"))
    (proj / "compose.override.yaml").write_text(yaml.dump({"services": {"svc2": {
        "user": b.uid_gid,
        "logging": {"driver": "json-file",
                    "options": {"max-size": "10m", "max-file": "3"}},
        "volumes": [f"{ds.TEMP_LEER}:/data2"]}}}, sort_keys=False))
    up()
    assert b.find_writable_masks(str(proj)) == {
        "testsvc": ["/documents"], "svc2": ["/data2"]}
    ctr = get_ctr(docs)
    assert ctr["new_mount"] is False              # known through the backup
    assert status(docs, ctr)["mount_mode"] == "masked"

    okup, err = b.run_and_apply(str(proj), lambda: b.harden_masks(str(proj)))
    assert okup, err
    assert b.find_writable_masks(str(proj)) == {}
    ctr = get_ctr(docs)
    assert exec_in(ctr, ["touch", "/documents/evil"])[0] != 0
    assert exec_in(get_ctr(data, "svc2"), ["touch", "/data2/evil"])[0] != 0
    assert os.listdir(ds.TEMP_LEER) == []
    assert override()["x-docker-shell"]["version"] == ds.STATE_VERSION
    T.ok("writable masks of v1.3 are found and made read-only")

    okup, err = b.reset_compose(str(proj))
    assert okup, err
    ctr = get_ctr(docs)
    assert ctr["new_mount"] is False and status(docs, ctr)["dest"] == "/documents"
    ctr = apply(docs, "rw")
    assert exec_in(ctr, ["cat", "/documents/doc.txt"]) == (0, "doc-content")
    T.ok("a folder v1.3 hid permanently keeps its container path after reset")


def s_unmask_permanent_main_only():
    fresh()
    ctr = persist(data, "main_only")
    assert exec_in(ctr, ["ls", "-A", "/data/sub1"]) == (0, "")
    ctr = apply(data, "ro", reset_subtree=True)   # the Unmask button
    assert exec_in(ctr, ["cat", "/data/sub1/a.txt"]) == (0, "sub1-content"), \
        "the subfolder hidden by the main compose file stayed hidden"
    assert exec_in(ctr, ["touch", "/data/sub1/x"])[0] != 0
    st = status(data, ctr)
    assert st["mount_mode"] == "ro" and st["hidden_subfolders"] == 0, st
    okup, err = b.reset_compose(str(proj))        # back to the permanent state
    assert okup, err
    assert exec_in(get_ctr(data), ["ls", "-A", "/data/sub1"]) == (0, "")
    T.ok("unmask after a permanent 'main folder only' shows the subfolders")


def s_literal_paths():
    fresh()
    # .env defines HOLIDAY=August: written unescaped, Compose would mount
    # "photosAugust" (and Docker would create it) instead of this folder
    odd = proj / "photos$HOLIDAY"
    colon = proj / "a:b"
    for folder in (odd, colon, proj / "photosAugust"):
        folder.mkdir(exist_ok=True)
    (colon / "part:label").mkdir(exist_ok=True)
    (odd / "p.txt").write_text("photo-content")
    (colon / "c.txt").write_text("colon-content")
    (colon / "part:label" / "l.txt").write_text("label-content")

    ctr = apply(odd, "rw")
    assert exec_in(ctr, ["cat", f"{odd}/p.txt"]) == (0, "photo-content"), \
        "another folder was mounted"
    assert inspect(ctr, "{{range .Mounts}}{{.Source}}\n{{end}}").count(
        "photosAugust") == 0
    ctr = apply(odd, "masked")
    assert exec_in(ctr, ["ls", "-A", str(odd)]) == (0, "")
    assert status(odd, ctr)["mount_mode"] == "masked"
    ctr = persist(odd, "ro")
    okup, err = b.reset_compose(str(proj))
    assert okup, err
    ctr = get_ctr(odd)
    assert ctr["new_mount"] is False
    assert exec_in(ctr, ["cat", f"{odd}/p.txt"]) == (0, "photo-content")
    assert exec_in(ctr, ["touch", f"{odd}/x"])[0] != 0
    T.ok("a folder name with '$' is mounted literally (override and main file)")

    ctr = apply(colon, "ro")
    assert exec_in(ctr, ["cat", f"{colon}/c.txt"]) == (0, "colon-content")
    assert exec_in(ctr, ["touch", f"{colon}/x"])[0] != 0
    ctr = apply(colon, "masked")
    assert exec_in(ctr, ["ls", "-A", str(colon)]) == (0, "")
    # "Main folder only" + "Make permanent" with a subfolder called
    # part:label used to leave an invalid main compose file behind
    ctr = persist(colon, "main_only")
    assert exec_in(ctr, ["cat", f"{colon}/c.txt"]) == (0, "colon-content")
    assert exec_in(ctr, ["ls", "-A", f"{colon}/part:label"]) == (0, "")
    assert status(colon, ctr)["mount_mode"] == "main_only"
    okup, err = b.reset_compose(str(proj))
    assert okup, err
    assert exec_in(get_ctr(colon), ["ls", "-A", f"{colon}/part:label"]) == (0, "")
    T.ok("folder names with ':' work through the long volume syntax")


# ── Second counter-review ────────────────────────────────────────

def s_same_files_for_check_and_start():
    side, shared, start = side_project(
        "cf", "services:\n  app:\n" + SLEEPER
        + "    volumes:\n      - @S@/shared:/shared\n")
    assert sh(start + ["up", "-d"], cwd=side).returncode == 0
    hide = {"target_folder": str(shared), "mount_mode": "masked",
            "ram_limit_gb": 1}

    def change(backend=b):
        return backend.run_and_apply(
            str(side), lambda: backend.write_override(str(side), "app", hide))

    # COMPOSE_FILE names the main file only: a plain `docker compose up`
    # by the user would start the project without the override
    (side / ".env").write_text("COMPOSE_FILE=compose.yaml\n")
    before = files(side)
    refused(change, "COMPOSE_FILE", str(side / "compose.yaml"))
    assert files(side) == before
    assert exec_in(side_ctr(side, shared), ["cat", "/shared/s.txt"])[0] == 0
    T.ok("COMPOSE_FILE that leaves the override out: refused, nothing written")

    # Even without that refusal the start reads what was checked: every
    # call names its files, COMPOSE_FILE has no say
    blind = ds.DockerBackend()
    blind._compose_file_setting = lambda compose_dir, info: None
    okup, err = change(blind)
    assert okup, err
    ctr = side_ctr(side, shared)
    assert exec_in(ctr, ["ls", "-A", "/shared"]) == (0, "")
    assert inspect(ctr, "{{.HostConfig.Memory}}") == str(ds.GIB)
    okup, err = blind.reset_compose(str(side))
    assert okup, err
    ctr = side_ctr(side, shared)
    assert exec_in(ctr, ["cat", "/shared/s.txt"]) == (0, "shared-content")
    assert inspect(ctr, "{{.HostConfig.Memory}}") == "0"
    T.ok("the started configuration is the checked one despite COMPOSE_FILE")

    # Naming both files does not help either: it works while the override
    # exists, and after a reset plain Compose no longer finds its files.
    okup, err = change(blind)                 # a project the tool manages
    assert okup, err
    (side / ".env").write_text(
        "COMPOSE_FILE=compose.yaml:compose.override.yaml\n")
    assert sh(["docker", "compose", "config", "-q"], cwd=side).returncode == 0
    before = files(side)
    okup, err = b.reset_compose(str(side))
    assert not okup and "COMPOSE_FILE" in err, err
    refused(change, "COMPOSE_FILE")
    assert files(side) == before
    # ... so the project is still one that plain Compose can read
    assert sh(["docker", "compose", "config", "-q"], cwd=side).returncode == 0
    (side / ".env").unlink()
    okup, err = b.reset_compose(str(side))
    assert okup, err
    T.ok("COMPOSE_FILE that names both files: left alone, project stays valid")


def s_project_changes_while_window_is_open():
    side, shared, start = side_project(
        "twin", "services:\n  app:\n" + SLEEPER
        + "    volumes:\n      - @S@/shared:/shared\n")
    assert sh(start + ["up", "-d"], cwd=side).returncode == 0
    window = ds.DockerBackend()
    assert window._project_info(str(side))["names"] == [side.name]

    # ... and then a second project is started from the same folder
    twin = ["docker", "compose", "-p", side.name + "-twin"]
    SIDE.append((twin, side))
    assert sh(twin + ["up", "-d"], cwd=side).returncode == 0
    before = files(side)
    refused(lambda: window.run_and_apply(
        str(side), lambda: window.write_override(str(side), "app", {
            "target_folder": str(shared), "mount_mode": "masked"})),
        side.name, side.name + "-twin")
    okup, err = window.apply_compose(str(side))
    assert not okup and side.name + "-twin" in err, err
    assert files(side) == before
    sh(twin + ["down", "-v", "-t", "1"], cwd=side)
    okup, err = window.run_and_apply(
        str(side), lambda: window.write_override(str(side), "app", {
            "target_folder": str(shared), "mount_mode": "masked"}))
    assert okup, err
    assert exec_in(side_ctr(side, shared), ["ls", "-A", "/shared"]) == (0, "")
    T.ok("a second project that appears after the window opened is noticed")

    # The project the window shows is REPLACED by another one in the same
    # folder: what was meant for the first must not reach the second
    meant = side_ctr(side, shared)["project"]
    assert meant == side.name
    assert sh(start + ["down", "-v", "-t", "1"], cwd=side).returncode == 0
    assert sh(twin + ["up", "-d"], cwd=side).returncode == 0
    other = side_ctr(side, shared)
    assert other["project"] == side.name + "-twin"
    before = files(side)
    show = {"target_folder": str(shared), "mount_mode": "rw"}
    refused(lambda: window.run_and_apply(
        str(side), lambda: window.write_override(str(side), "app", show),
        project=meant), f"'{meant}'", side.name + "-twin")
    okup, err = window.reset_compose(str(side), project=meant)
    assert not okup and f"'{meant}'" in err, err
    assert files(side) == before
    assert side_ctr(side, shared)["id"] == other["id"], \
        "the other project was restarted"
    assert sh(["docker", "ps", "-aq", "--filter",
               f"label=com.docker.compose.project={meant}"]).stdout.split() == []
    T.ok("a change meant for one project does not reach its successor")


def s_paths_from_main_file_and_state():
    fresh()
    apply(neu, "rw", new_dest="/mnt/new")        # added by the tool ...
    (proj / "compose.yaml").write_text(ORIG.replace(
        f"      - {docs}:/documents\n",
        f"      - {docs}:/documents\n      - {neu}:/inmain\n"))
    up()                                         # ... and later by hand
    ctr = get_ctr(neu)
    st = status(neu, ctr)
    assert st["dests"] == ["/inmain", "/mnt/new"] and st["mount_points"] == 2, st
    for path in ("/inmain", "/mnt/new"):
        assert exec_in(ctr, ["cat", f"{path}/new.txt"]) == (0, "new-content")

    ctr = apply(neu, "masked")
    for path in ("/inmain", "/mnt/new"):
        assert exec_in(ctr, ["ls", "-A", path]) == (0, ""), \
            f"the folder is still visible at {path}"
    assert status(neu, ctr)["mount_mode"] == "masked"

    ctr = apply(neu, "ro")
    for path in ("/inmain", "/mnt/new"):
        assert exec_in(ctr, ["cat", f"{path}/new.txt"]) == (0, "new-content")
        assert exec_in(ctr, ["touch", f"{path}/x"])[0] != 0, path
    T.ok("paths from the main file and from the tool's own state: both covered")


def s_inherited_settings():
    # user, logging, profile and memory limit come from another file
    side, shared, start = side_project(
        "ext", "services:\n  app:\n    extends:\n      file: base.yml\n"
        "      service: base\n    volumes:\n      - @S@/shared:/shared\n"
        "  plain:\n" + SLEEPER, "--profile", "debug")
    (side / "base.yml").write_text(
        "services:\n  base:\n" + SLEEPER + '    user: "2345:2345"\n'
        "    logging:\n      driver: local\n    profiles: [debug]\n"
        "    mem_limit: 64m\n")
    assert sh(start + ["up", "-d"], cwd=side).returncode == 0
    original = (side / "compose.yaml").read_text()

    def facts(ctr):
        return (exec_in(ctr, ["id", "-u"])[1],
                inspect(ctr, "{{.HostConfig.LogConfig.Type}}"),
                inspect(ctr, "{{.HostConfig.Memory}}"))

    ctr = side_ctr(side, shared)
    assert facts(ctr) == ("2345", "local", str(64 * ds.MIB)), facts(ctr)

    def change(config):
        okup, err = b.run_and_apply(
            str(side), lambda: b.write_override(str(side), "app", config))
        assert okup, err
        return side_ctr(side, shared)

    # A folder action that says nothing about RAM
    new = change({"target_folder": str(shared), "mount_mode": "ro"})
    assert new["id"] != ctr["id"], \
        "the service of the inherited profile was not restarted"
    assert b.get_status(new["id"], str(shared), str(side), "app")[
        "mount_mode"] == "ro"
    assert facts(new) == ("2345", "local", str(64 * ds.MIB)), facts(new)
    T.ok("extends: inherited user, logging, profile and memory limit are kept")

    ctr = change({"target_folder": str(shared), "mount_mode": "ro",
                  "ram_limit_gb": 1})
    assert facts(ctr) == ("2345", "local", str(ds.GIB)), facts(ctr)
    okup, err = b.run_and_apply(
        str(side), lambda: b.persist_to_main(str(side), "app", {
            "target_folder": str(shared), "mount_mode": "ro"}))
    assert okup, err
    assert ds.load_compose_yaml(side / "compose.yaml")["services"]["app"][
        "mem_limit"] == "1G"
    okup, err = b.reset_compose(str(side))
    assert okup, err
    ctr = side_ctr(side, shared)
    assert facts(ctr) == ("2345", "local", str(ds.GIB)), facts(ctr)
    T.ok("extends: a new memory limit replaces the inherited one, also for good")

    # "No limit", made permanent, over a limit that is inherited: it must
    # not come back with the reset
    (side / "compose.yaml").write_text(original)
    okup, err = b.apply_compose(str(side))
    assert okup, err
    assert facts(side_ctr(side, shared))[2] == str(64 * ds.MIB)
    okup, err = b.run_and_apply(
        str(side), lambda: b.persist_to_main(str(side), "app", {
            "target_folder": str(shared), "mount_mode": "ro",
            "ram_limit_gb": 0}))
    assert okup, err
    assert facts(side_ctr(side, shared))[2] == "0"
    okup, err = b.reset_compose(str(side))
    assert okup, err
    assert facts(side_ctr(side, shared)) == ("2345", "local", "0"), \
        "the inherited limit is back after the reset"
    T.ok("extends: 'no limit' made permanent survives the reset")

    # The file the service extends is edited while a window is open
    (side / "compose.yaml").write_text(original)
    (side / "base.yml").write_text(
        "services:\n  base:\n" + SLEEPER + "    profiles: [debug]\n")
    window = ds.DockerBackend()
    okup, err = window.apply_compose(str(side))
    assert okup, err
    ctr = side_ctr(side, shared)
    assert window.get_status(ctr["id"], str(shared), str(side), "app")
    assert exec_in(ctr, ["id", "-u"])[1] == "0"
    (side / "base.yml").write_text(
        "services:\n  base:\n" + SLEEPER + '    user: "2345:2345"\n'
        "    logging:\n      driver: local\n    profiles: [debug]\n")
    okup, err = window.run_and_apply(
        str(side), lambda: window.write_override(str(side), "app", {
            "target_folder": str(shared), "mount_mode": "ro"}))
    assert okup, err
    ctr = side_ctr(side, shared)
    assert facts(ctr)[:2] == ("2345", "local"), facts(ctr)
    T.ok("extends: the extended file is read again for every change")


def s_untouched_ram_is_kept():
    fresh()
    apply(data, "rw", ram=2)
    # A second window, opened earlier, changes another folder. It did not
    # touch its RAM control, so it says nothing about RAM.
    window = ds.DockerBackend()
    okup, err = window.run_and_apply(
        str(proj), lambda: window.write_override(str(proj), "testsvc", {
            "target_folder": str(docs), "mount_mode": "masked"}))
    assert okup, err
    ctr = get_ctr(data)
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, "")
    assert status(data, ctr)["memory_bytes"] == 2 * ds.GIB, \
        "the other window reset the RAM limit"
    T.ok("a window that did not touch the RAM limit leaves it alone")


def s_symlinked_compose_file():
    side, shared, start = side_project(
        "link", "services:\n  app:\n" + SLEEPER
        + "    volumes:\n      - @S@/shared:/shared\n")
    stacks = side / "stacks"
    stacks.mkdir()
    (side / "compose.yaml").rename(stacks / "stack.yaml")
    (side / "compose.yaml").symlink_to("stacks/stack.yaml")
    assert sh(start + ["up", "-d"], cwd=side).returncode == 0

    def permanent(folder, mode):
        return b.run_and_apply(
            str(side), lambda: b.persist_to_main(str(side), "app", {
                "target_folder": str(folder), "mount_mode": mode}))

    okup, err = permanent(shared, "ro")
    assert okup, err
    assert os.readlink(side / "compose.yaml") == "stacks/stack.yaml"
    assert f"{shared}:/shared:ro" in (stacks / "stack.yaml").read_text()
    ctr = side_ctr(side, shared)
    assert exec_in(ctr, ["touch", "/shared/x"])[0] != 0

    # a start that fails (mask below a read-only mount, folder missing)
    before, target = files(side), (stacks / "stack.yaml").read_bytes()
    okup, err = permanent(shared / "ghost", "masked")
    assert not okup and "previous configuration was restored" in err, err
    assert (side / "compose.yaml").is_symlink(), \
        "the link was replaced by a regular file"
    assert os.readlink(side / "compose.yaml") == "stacks/stack.yaml"
    assert files(side) == before
    assert (stacks / "stack.yaml").read_bytes() == target
    assert exec_in(side_ctr(side, shared), ["cat", "/shared/s.txt"]) == (
        0, "shared-content")
    T.ok("a compose file that is a symlink stays one, also after an undo")


# ── Third counter-review ─────────────────────────────────────────

def s_services_keep_their_own_paths():
    side = project_dir("svc")
    data_, notes, other = side / "data", side / "notes", side / "other"
    for folder, text in ((data_, "data"), (notes, "notes"), (other, "other")):
        folder.mkdir(parents=True)
        (folder / "f.txt").write_text(text)
    (side / "compose.yaml").write_text(
        "services:\n  a:\n" + SLEEPER + "  b:\n" + SLEEPER
        + f"    volumes:\n      - {data_}:/data-b\n      - {notes}:/work\n"
          "      - cache:/cache\nvolumes:\n  cache:\n")
    start = ["docker", "compose", "-p", side.name]
    SIDE.append((start, side))
    assert sh(start + ["up", "-d"], cwd=side).returncode == 0

    def change(service, folder, mode, **extra):
        config = dict({"target_folder": str(folder), "mount_mode": mode},
                      **extra)
        okup, err = b.run_and_apply(
            str(side), lambda: b.write_override(str(side), service, config))
        assert okup, err
        return side_ctr(side, folder, service)

    # service a gets data through the tool — at /work
    ctr_a = change("a", data_, "rw", new_dest="/work")
    assert exec_in(ctr_a, ["cat", "/work/f.txt"]) == (0, "data")
    # a change of data in b: b's /work is notes and stays notes
    ctr_b = change("b", data_, "ro")
    assert exec_in(ctr_b, ["cat", "/work/f.txt"]) == (0, "notes"), \
        "the share of another folder was redirected"
    assert exec_in(ctr_b, ["cat", "/data-b/f.txt"]) == (0, "data")
    assert exec_in(ctr_b, ["touch", "/data-b/x"])[0] != 0
    assert exec_in(ctr_b, ["touch", "/work/x"])[0] == 0
    (notes / "x").unlink()
    st = b.get_status(ctr_b["id"], str(data_), str(side), "b")
    assert st["dests"] == ["/data-b"] and st["mount_mode"] == "ro", st
    T.ok("a container path known from one service is not applied to another")

    # a new folder is never put where the service has something else
    before = files(side)
    for dest, owner in (("/work", str(notes)), ("/cache", "cache")):
        refused(lambda: b.run_and_apply(
            str(side), lambda: b.write_override(str(side), "b", {
                "target_folder": str(other), "mount_mode": "rw",
                "new_dest": dest})), dest, "already in use", owner)
    assert files(side) == before
    assert exec_in(side_ctr(side, notes, "b"), ["cat", "/work/f.txt"]) == (
        0, "notes")
    T.ok("a container path that is taken is refused for a new folder")


def s_view_of_a_replaced_container():
    fresh()
    seen = get_ctr(data)                 # what a window shows ...
    assert seen["project"] == proj.name
    apply(data, "rw", ram=2)             # ... then another window changes
    now = get_ctr(data)                  #     the project
    assert now["id"] != seen["id"]
    before = files()
    hide = {"target_folder": str(docs), "mount_mode": "masked"}

    def press_ok(view):
        return b.run_and_apply(
            str(proj), lambda: b.write_override(str(proj), "testsvc", hide),
            project=view["project"], container=view["id"])

    try:
        press_ok(seen)
        raise AssertionError("a change from an outdated view was applied")
    except ds.StaleViewError:
        pass
    assert files() == before and get_ctr(data)["id"] == now["id"]
    okup, err = press_ok(now)
    assert okup, err
    ctr = get_ctr(data)
    assert exec_in(ctr, ["ls", "-A", "/documents"]) == (0, "")
    assert status(data, ctr)["memory_bytes"] == 2 * ds.GIB
    T.ok("a view of a container that was replaced cannot change the project")


def s_incomplete_undo():
    if os.geteuid() == 0:
        print("  (skipped: root can always write, the undo cannot fail here)")
        return
    side, shared, start = side_project(
        "undo", "services:\n  app:\n" + SLEEPER
        + "    volumes:\n      - @S@/shared:/shared\n")
    assert sh(start + ["up", "-d"], cwd=side).returncode == 0
    okup, err = b.run_and_apply(
        str(side), lambda: b.write_override(str(side), "app", {
            "target_folder": str(shared), "mount_mode": "ro"}))
    assert okup, err
    before = files(side)
    ghost = {"target_folder": str(shared / "ghost"), "mount_mode": "masked",
             "ram_limit_gb": 2}

    def change():
        b.persist_to_main(str(side), "app", ghost)
        os.chmod(side, 0o555)      # from now on nothing can be written here

    try:
        # The start fails (mask below a read-only mount, folder missing) —
        # and the files cannot be put back
        okup, err = b.run_and_apply(str(side), change)
    finally:
        os.chmod(side, 0o755)
    assert not okup, "started with a mask it cannot mount"
    assert "could NOT be put back" in err and str(side / "compose.yaml") in err, err
    assert "was restored" not in err and "were restored" not in err, err
    assert files(side) != before             # and that is what was said
    # put back by hand, as the message asks
    for name in [n for n in files(side) if n not in before]:
        (side / name).unlink()
    for name, content in before.items():
        (side / name).write_bytes(content)
    okup, err = b.apply_compose(str(side))
    assert okup, err
    assert exec_in(side_ctr(side, shared), ["cat", "/shared/s.txt"]) == (
        0, "shared-content")
    T.ok("an undo that cannot write the files back says so")


def main():
    if shutil.which("docker") is None or sh(["docker", "ps", "-q"]).returncode != 0:
        return skip("docker not available")

    proj.mkdir(parents=True)
    make_tree()
    (proj / "compose.yaml").write_text(ORIG)
    try:
        r = compose(proj, "up", "-d")
        assert r.returncode == 0, r.stderr

        for scenario in (s_resolution, s_modes, s_other_folders_and_services,
                         s_hidden_subfolder, s_rejected_configuration,
                         s_new_folder, s_variable_source,
                         s_network, s_ram, s_reset_and_inherited,
                         s_preset_naming, s_make_permanent,
                         s_permanently_hidden, s_orphaned_masks,
                         s_remove_share, s_override_name,
                         s_project_as_started, s_two_mount_points,
                         s_remove_share_resolved,
                         s_failed_start_is_rolled_back,
                         s_legacy_permanent_mask,
                         s_unmask_permanent_main_only, s_literal_paths,
                         s_same_files_for_check_and_start,
                         s_project_changes_while_window_is_open,
                         s_paths_from_main_file_and_state,
                         s_inherited_settings, s_untouched_ram_is_kept,
                         s_symlinked_compose_file,
                         s_services_keep_their_own_paths,
                         s_view_of_a_replaced_container, s_incomplete_undo):
            scenario()

        assert os.listdir(ds.TEMP_LEER) == [], "sacrificial folder not empty"
        print(f"\nALL {T.passed} TESTS PASSED")
        return 0

    finally:
        # Only this run's projects: their names are unique (see
        # project_dir) and given explicitly, never left to the directory
        # or the environment
        compose(proj, "down", "-v", "-t", "1")
        remove_project(proj.name)
        for start, side in SIDE:
            sh(start + ["down", "-v", "-t", "1"], cwd=side)
            remove_project(start[start.index("-p") + 1])
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
