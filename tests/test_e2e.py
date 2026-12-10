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

from _common import SANDBOX, Counter, cleanup, load_app, sh, skip

ds = load_app()
T = Counter()

proj = Path(SANDBOX) / "proj"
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
    (proj / ".env").write_text(f"MEDIA_DIR={proj}\n")


def up():
    okup, err = b.apply_compose(str(proj))
    assert okup, err


def fresh():
    """Back to the original project: no override, no backups."""
    make_tree()
    (proj / "compose.yaml").write_text(ORIG)
    for name in ("compose.override.yaml", ".docker_shell_compose_bak",
                 ".docker_shell_override_bak"):
        if (proj / name).exists():
            (proj / name).unlink()
    up()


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
    b.write_override(str(proj), service, config)
    up()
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

    # A container path Compose cannot parse never reaches the override ...
    for bad in ("/mnt/a:b", "relative/path"):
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
    # preset naming for added folders + mapping in the state keeps the
    # container path resolvable across mask/unmask
    ds._CFG["add_new_mode"] = "preset"
    ds._CFG["add_new_preset"] = "/mnt/{name}"
    try:
        assert get_ctr(neu)["new_mount"] is True
        ctr = apply(neu, "rw")
        assert exec_in(ctr, ["cat", "/mnt/newfolder/new.txt"]) == (0, "new-content")
        assert override()["x-docker-shell"]["mounts"][str(neu)] == "/mnt/newfolder"
        ctr = apply(neu, "masked")   # must still be resolvable while masked
        st = status(neu, ctr)
        assert st["mount_mode"] == "masked" and st["dest"] == "/mnt/newfolder", st
        ctr = apply(neu, "rw")
        assert exec_in(ctr, ["cat", "/mnt/newfolder/new.txt"]) == (0, "new-content")
        okup, err = b.remove_share(str(proj), "testsvc", str(neu))
        assert okup, err
        mounts = override()["x-docker-shell"].get("mounts") or {}
        assert str(neu) not in mounts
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

    config = {"target_folder": str(data), "mount_mode": "ro", "ram_limit_gb": 1}
    b.persist_to_main(str(proj), "testsvc", config)
    b.write_override(str(proj), "testsvc", config)
    up()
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
    config = {"target_folder": str(docs), "mount_mode": "masked",
              "ram_limit_gb": 0}
    b.persist_to_main(str(proj), "testsvc", config)
    b.write_override(str(proj), "testsvc", config)
    up()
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


def main():
    if shutil.which("docker") is None or sh(["docker", "ps", "-q"]).returncode != 0:
        return skip("docker not available")

    proj.mkdir(parents=True)
    make_tree()
    (proj / "compose.yaml").write_text(ORIG)
    try:
        r = sh(["docker", "compose", "up", "-d"], cwd=proj)
        assert r.returncode == 0, r.stderr

        for scenario in (s_resolution, s_modes, s_other_folders_and_services,
                         s_hidden_subfolder, s_rejected_configuration,
                         s_new_folder, s_variable_source,
                         s_network, s_ram, s_reset_and_inherited,
                         s_preset_naming, s_make_permanent,
                         s_permanently_hidden, s_orphaned_masks,
                         s_remove_share):
            scenario()

        assert os.listdir(ds.TEMP_LEER) == [], "sacrificial folder not empty"
        print(f"\nALL {T.passed} TESTS PASSED")
        return 0

    finally:
        sh(["docker", "compose", "down", "-v", "-t", "1"], cwd=proj)
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
