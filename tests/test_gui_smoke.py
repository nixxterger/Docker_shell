#!/usr/bin/env python3
"""GUI smoke test: build the real window and drive the config panel with a
fake backend (no Docker involved).

Needs customtkinter and a display; without them the test is skipped.
Headless:  xvfb-run -a python3 tests/test_gui_smoke.py
"""

import sys
import time
from pathlib import Path

from _common import SANDBOX, Counter, cleanup, skip

T = Counter()


class FakeBackend:
    """Records what the GUI asks for."""

    def __init__(self):
        self.calls = []
        self.status = None
        self.raise_once = None        # "foreign" | "unclear"
        self.fail = None              # error text of a failed apply
        self.kind = "current"         # what override_kind reports
        self.legacy_network = []      # services legacy_network_services reports
        self.writable = {}            # what find_writable_masks reports
        self.stuck = False            # the container ignores a change (a
                                      # mount the tool does not manage)
        self.gone = False             # the container is not listed any more
        self.stale = False            # the view of the window is outdated
        self.projects = []            # (project, container) of every change
        self.ds = None

    def _becomes(self, mode):
        """The container shows the folder the way it was asked for."""
        if self.status is not None and not self.stuck:
            self.status = dict(self.status, mount_mode=mode)

    def override_backup_path(self, compose_dir):
        return Path(compose_dir) / ".docker_shell_override_bak"

    def scan_containers(self, target_folder=None):
        standalone = {"id": "c2", "name": "standalone", "service_name": None,
                      "compose_dir": None, "warning": True}
        if self.gone:
            return [standalone]
        return [
            {"id": "c1", "name": "proj-app-1", "service_name": "app",
             "compose_dir": "/proj", "project": "proj", "warning": False,
             "new_mount": False},
            # same folder and service, but ANOTHER project
            {"id": "c3", "name": "twin-app-1", "service_name": "app",
             "compose_dir": "/proj", "project": "twin", "warning": False,
             "new_mount": False},
            standalone,
        ]

    def get_status(self, cid, folder, compose_dir=None, service_name=None):
        return self.status

    def find_orphaned_masks(self, compose_dir, service_name):
        return []

    def find_writable_masks(self, compose_dir):
        return self.writable

    def harden_masks(self, compose_dir):
        self.calls.append(("harden",))
        self.writable = {}
        return 1

    def legacy_network_services(self, compose_dir):
        return self.legacy_network

    def override_kind(self, compose_dir):
        return self.kind, Path(compose_dir) / "compose.override.yaml"

    def run_and_apply(self, compose_dir, change=None, override=None,
                      project=None, container=None):
        """Like the real one: all or nothing, the change runs inside."""
        self.projects.append((project, container))
        if self.stale:
            self.stale = False
            raise self.ds.StaleViewError("the container has been replaced")
        if self.raise_once and override is None:
            error = {"foreign": self.ds.ForeignOverrideError,
                     "unclear": self.ds.UnclearOverrideError}[self.raise_once]
            self.raise_once = None
            raise error("/proj/compose.override.yaml")
        if override:
            self.calls.append((override,))
        if change:
            change()
        self.calls.append(("apply",))
        return (False, self.fail) if self.fail else (True, None)

    def write_override(self, compose_dir, service_name, config):
        self.calls.append(("write_override", service_name, dict(config)))
        self._becomes(config["mount_mode"])

    def persist_to_main(self, compose_dir, service_name, config):
        self.calls.append(("persist_to_main", service_name, dict(config)))
        self._becomes(config["mount_mode"])

    def remove_share(self, compose_dir, service_name, folder, apply=True):
        self.calls.append(("remove_share", service_name, folder, apply))
        self._becomes(None)
        return True, None

    def reset_compose(self, compose_dir, undo_legacy_network=False,
                      remove_unclear_override=False, project=None,
                      container=None):
        self.projects.append((project, container))
        if self.stale:
            self.stale = False
            raise self.ds.StaleViewError("the container has been replaced")
        self.calls.append(("reset", undo_legacy_network,
                           remove_unclear_override))
        return True, None


def status(mode="rw", **kw):
    st = {"is_isolated": False, "memory_gb": 0, "memory_bytes": 0,
          "mounts": [], "mount_mode": mode, "inherited": False,
          "has_parent_mount": False, "hidden_subfolders": 0,
          "dest": "/data", "dests": ["/data"], "mount_points": 1,
          "live_dest": None, "live_dests": []}
    st.update(kw)
    return st


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


def main():
    try:
        import customtkinter  # noqa: F401
        import tkinter
    except ImportError as e:
        return skip(f"GUI toolkit not installed ({e})")

    from _common import load_app
    ds = load_app(stub_gui=False)

    backend = FakeBackend()
    backend.ds = ds
    ds.DockerBackend = lambda: backend
    asked, errors, warnings = [], [], []
    answers = {"yesno": True, "yesnocancel": True}

    def ask(kind):
        def dialog(*a, **k):
            asked.append(a)
            return answers[kind]
        return dialog

    ds.messagebox.askyesno = ask("yesno")
    ds.messagebox.askyesnocancel = ask("yesnocancel")
    ds.messagebox.showerror = lambda *a, **k: errors.append(a)
    ds.messagebox.showwarning = lambda *a, **k: warnings.append(a)

    folder = Path(SANDBOX) / "folder"
    folder.mkdir()
    try:
        app = ds.DockerShellApp(str(folder))
    except tkinter.TclError as e:
        return skip(f"no usable display ({e})")

    try:
        quits = []
        app.quit = lambda: quits.append(True)
        app.update()
        container = backend.scan_containers()[1]     # of project "twin"
        mib, gib = ds.MIB, ds.GIB

        # A panel looks at the project 150 ms after it opens (orphaned and
        # writable masks). When that timer is due depends on the speed of
        # the machine, so the check only takes effect here when the test
        # asks for it; that a panel does schedule it is checked below.
        health = {"on": False, "calls": 0}
        check_health = app._check_health

        def gated_health(shown):
            health["calls"] += 1
            if health["on"]:
                check_health(shown)
        app._check_health = gated_health

        def show(st):
            backend.status = st
            backend.calls.clear()
            app.show_config(container)
            app.update()

        def state(widget):
            return str(widget.cget("state"))

        # ── read-write folder, 512 MB limit, one hidden subfolder ──
        show(status("rw", memory_bytes=512 * mib, memory_gb=1,
                    hidden_subfolders=1))
        deadline = time.monotonic() + 10
        while not health["calls"] and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        assert health["calls"], "the panel did not schedule its health check"
        text = app.lbl_status.cget("text")
        assert "512 MB" in text and "Read-Write (1 subfolder(s) hidden)" in text, text
        assert app.dropdown_mount.get() == "Read-Write"
        assert app.toggle_ram.get() and app.toggle_network.get()
        assert state(app.btn_ram_plus) == "normal"      # limit active -> usable
        assert state(app.btn_remove) == "normal"
        assert app.lbl_ram_value.cget("text") == "512 MB"   # not rounded up
        config = app._collect_config()
        # RAM and network belong to the whole service. What this window
        # did not touch is not sent: another window may have changed it.
        assert "ram_limit_gb" not in config and "ram_limit_bytes" not in config
        assert "enable_network" not in config
        app._on_apply()
        sent = backend.calls[0][2]
        assert sorted(sent) == ["mount_mode", "target_folder"], sent
        T.ok("status line, exact RAM limit; untouched RAM and network not sent")

        quits.clear()
        show(status("rw", memory_bytes=512 * mib, memory_gb=1))
        app._ram_increase()
        assert app.lbl_ram_value.cget("text") == "1 GB"
        config = app._collect_config()
        assert config["ram_limit_gb"] == 1 and config["ram_limit_bytes"] is None
        app._set_ram_stepper(1, exact_bytes=int(1.5 * gib))
        assert app.lbl_ram_value.cget("text") == "1.5 GB"
        assert app._collect_config()["ram_limit_bytes"] == int(1.5 * gib)
        app._ram_decrease()
        assert app.lbl_ram_value.cget("text") == "1 GB"
        app.toggle_network.deselect()
        assert app._collect_config()["enable_network"] is False
        T.ok("RAM stepper snaps to whole GB; changed RAM and network are sent")

        # ── OK: one override write, then compose up, then close ──
        app._on_apply()
        names = [c[0] for c in backend.calls]
        assert names == ["write_override", "apply"], names
        sent = backend.calls[0][2]
        assert sent["mount_mode"] == "rw" and sent["enable_network"] is False
        assert sent["ram_limit_gb"] == 1
        assert quits == [True]
        T.ok("OK applies folder, RAM and network in one go")

        # switching the limit off is a change as well; a limit above the
        # stepper's range is kept to the byte
        show(status("rw", memory_bytes=2 * gib, memory_gb=2))
        app.toggle_ram.deselect()
        config = app._collect_config()
        assert config["ram_limit_gb"] == 0 and config["ram_limit_bytes"] is None
        show(status("rw", memory_bytes=100 * gib, memory_gb=100))
        assert "ram_limit_gb" not in app._collect_config()
        app.dropdown_mount.set("Read-Only")
        assert "ram_limit_gb" not in app._collect_config()
        T.ok("RAM limit: switching off is sent, an unusual value is left alone")

        # ── folder inside a parent mount: no share of its own ──
        show(status("ro", inherited=True, has_parent_mount=True))
        assert "Read-Only (inherited)" in app.lbl_status.cget("text")
        assert state(app.btn_remove) == "disabled"
        assert "parent folder" in app.tip_remove.text
        assert state(app.btn_ram_plus) == "disabled"    # no limit -> stepper off
        T.ok("inherited folder: 'Remove share' is disabled and explains why")

        # ── folder that is not mounted yet ──
        show(status(None))
        assert app.banner_new_mount.winfo_manager() == "pack"
        assert app.dropdown_mount.get() == "Read-Only"  # safe default
        assert state(app.btn_remove) == "disabled"
        show(status("masked", live_dest="/media", live_dests=["/media"],
                    dest="/media", dests=["/media"]))
        assert app.banner_new_mount.winfo_manager() == ""
        assert app.dropdown_mount.get() == "Hidden (masked)"
        assert app._collect_config()["live_dests"] == ["/media"]
        T.ok("new-folder banner, default mode, live container path passed on")

        # ── unmask / make permanent / remove share ──
        app._on_demask()
        sent = backend.calls[0][2]
        assert sent["mount_mode"] == "ro" and sent["reset_subtree"] is True
        show(status("ro"))
        app._on_persist()
        names = [c[0] for c in backend.calls]
        # one step: main file and override are checked and written together
        assert names == ["persist_to_main", "apply"], names
        assert "survives a reset" in app.lbl_status.cget("text")
        show(status("ro"))
        app._on_remove()
        assert backend.calls == [("remove_share", "app", str(folder), False),
                                 ("apply",)], backend.calls
        T.ok("unmask, make permanent, remove share call the backend correctly")

        # ── the project already has an override of its own ──
        show(status("rw"))
        asked.clear()
        backend.raise_once = "foreign"
        app._on_apply()
        names = [c[0] for c in backend.calls]
        assert names == ["adopt", "write_override", "apply"], names
        assert len(asked) == 1 and ".docker_shell_override_bak" in asked[0][1]
        T.ok("foreign override: asks first, then sets it aside and continues")

        # ── an override that only LOOKS like one of an older version ──
        for answer, expected in ((True, ["claim", "write_override", "apply"]),
                                 (False, ["adopt", "write_override", "apply"]),
                                 (None, [])):
            show(status("rw"))
            asked.clear()
            answers["yesnocancel"] = answer
            backend.raise_once = "unclear"
            app._on_apply()
            assert [c[0] for c in backend.calls] == expected, (answer, backend.calls)
            assert len(asked) == 1 and "cannot be told for sure" in asked[0][1]
        show(status("rw"))
        asked.clear()
        backend.kind, answers["yesnocancel"] = "unclear", False
        app._on_reset_project()
        assert backend.calls == [("reset", False, False)], backend.calls
        assert len(asked) == 2                    # reset?, whose file is it?
        backend.calls.clear()
        answers["yesnocancel"] = True
        app._on_reset_project()
        assert backend.calls == [("reset", False, True)], backend.calls
        backend.kind = "current"
        T.ok("look-alike override: the user decides whose file it is")

        # ── network_mode: none in the main file, maybe from v1.3 ──
        backend.legacy_network = ["app"]
        for answer in (True, False):
            show(status("rw", is_isolated=True))
            asked.clear()
            answers["yesno"] = answer
            app.toggle_network.select()           # switch the network on
            app._on_apply()
            sent = backend.calls[0][2]
            assert sent["enable_network"] is True
            assert sent.get("undo_legacy_network", False) is answer, sent
            assert len(asked) == 1 and "network_mode: none" in asked[0][1]
        answers["yesno"] = True
        show(status("rw"))
        asked.clear()
        app._on_apply()                           # switch untouched: no question
        assert asked == [] and "undo_legacy_network" not in backend.calls[0][2]
        backend.calls.clear()
        app._on_reset_project()
        assert backend.calls == [("reset", True, False)], backend.calls
        backend.legacy_network = []
        T.ok("network entry of an older version is only removed after asking")

        # ── writable masks of an older version, several mount points ──
        show(status("masked", mount_points=2, dests=["/data", "/mirror"]))
        assert "Hidden (masked) (2 mount points)" in app.lbl_status.cget("text")
        backend.writable = {"app": ["/data"]}
        asked.clear()
        health["on"] = True
        app._check_health(container)
        assert backend.calls == [("harden",), ("apply",)], backend.calls
        assert len(asked) == 1 and "app: /data" in asked[0][1]
        backend.writable = {"app": ["/data"]}
        asked.clear()
        app._check_health(container)              # asked once per window
        assert asked == []
        health["on"] = False
        backend.writable = {}
        T.ok("writable masks are offered for repair; mount points are shown")

        # ── the change failed: say so and stay open ──
        show(status("rw"))
        quits.clear()
        backend.fail = "docker compose up failed\n\nThe previous configuration was restored."
        app._on_apply()
        assert len(errors) == 1 and "was restored" in errors[0][1], errors
        assert quits == []
        backend.fail = None
        errors.clear()
        T.ok("a failed change is reported, the window stays open")

        # ── applied, but the container does not do what was asked ──
        show(status("rw"))
        quits.clear()
        backend.stuck = True
        app.dropdown_mount.set("Hidden (masked)")
        app._on_apply()
        assert [c[0] for c in backend.calls] == ["write_override", "apply"]
        assert len(warnings) == 1, warnings
        assert "Requested: Hidden (masked)" in warnings[0][1]
        assert "In the container: Read-Write" in warnings[0][1]
        assert quits == [], "closed although the folder is still open"
        assert "Read-Write" in app.lbl_status.cget("text")
        warnings.clear()
        app._on_remove()
        assert len(warnings) == 1 and "Requested: Not mounted" in warnings[0][1]
        backend.stuck = False
        warnings.clear()
        T.ok("a result that differs from the request is shown, window stays open")

        # ── applied, but afterwards the container cannot be found ──
        show(status("rw"))
        quits.clear()
        backend.gone = True
        app.dropdown_mount.set("Hidden (masked)")
        app._on_apply()
        assert [c[0] for c in backend.calls] == ["write_override", "apply"]
        assert len(warnings) == 1 and "is unknown" in warnings[0][1], warnings
        assert quits == [], "closed without knowing the result"
        assert "could not be read" in app.lbl_status.cget("text")
        backend.gone = False
        warnings.clear()
        T.ok("a result that cannot be read is not taken for a good one")

        # ── the panel's view is outdated: nothing is applied, it reloads ──
        for press in (app._on_apply, app._on_reset_project):
            show(status("rw"))
            quits.clear()
            backend.stale = True
            backend.status = status("masked")   # what is true by now
            app.dropdown_mount.set("Read-Only")
            press()
            assert [c[0] for c in backend.calls] == [], backend.calls
            assert len(warnings) == 1 and "replaced" in warnings[0][1], warnings
            assert quits == [] and errors == []
            assert "Hidden (masked)" in app.lbl_status.cget("text")
            assert app.dropdown_mount.get() == "Hidden (masked)"
            warnings.clear()
        T.ok("an outdated view changes nothing: the panel reloads and says so")

        # ── every change was made for the container the panel shows ──
        assert backend.projects and set(backend.projects) == {("twin", "c3")}, \
            set(backend.projects)
        assert app._find_container("app", "/proj")["id"] == "c3"
        T.ok("changes and resets name the project and container of the panel")

        # ── status cannot be read: nothing may be applied ──
        show(None)
        assert all(state(btn) == "disabled" for btn in (
            app.btn_ok, app.btn_demask, app.btn_persist, app.btn_remove))
        app._on_apply()
        app._on_persist()
        assert backend.calls == []
        T.ok("unreadable status blocks all actions")

        # ── settings dialog ──
        app._open_settings()
        app.update()
        dialog = [w for w in app.winfo_children()
                  if isinstance(w, ds.ctk.CTkToplevel)][0]
        save = [w for w in walk(dialog) if isinstance(w, ds.ctk.CTkButton)
                and w.cget("text") == "Save"][0]
        save.invoke()
        app.update()
        assert ds._CFG["run_as_user"] is True
        assert ds._CFG["network_scope"] == "all"
        assert ds.CONFIG_FILE.exists()
        T.ok("settings dialog opens and saves (incl. run-as-user option)")

        assert errors == [] and warnings == [], (errors, warnings)
        print(f"\nALL {T.passed} GUI TESTS PASSED")
        return 0
    finally:
        try:
            app.destroy()
        except Exception:
            pass
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
