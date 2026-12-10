#!/usr/bin/env python3
"""GUI smoke test: build the real window and drive the config panel with a
fake backend (no Docker involved).

Needs customtkinter and a display; without them the test is skipped.
Headless:  xvfb-run -a python3 tests/test_gui_smoke.py
"""

import sys
from pathlib import Path

from _common import SANDBOX, Counter, cleanup, skip

T = Counter()


class FakeBackend:
    """Records what the GUI asks for."""

    def __init__(self):
        self.calls = []
        self.status = None
        self.foreign_once = False
        self.ds = None

    def override_backup_path(self, compose_dir):
        return Path(compose_dir) / ".docker_shell_override_bak"

    def scan_containers(self, target_folder=None):
        return [
            {"id": "c1", "name": "proj-app-1", "service_name": "app",
             "compose_dir": "/proj", "warning": False, "new_mount": False},
            {"id": "c2", "name": "standalone", "service_name": None,
             "compose_dir": None, "warning": True},
        ]

    def get_status(self, cid, folder, compose_dir=None, service_name=None):
        return self.status

    def find_orphaned_masks(self, compose_dir, service_name):
        return []

    def check_override(self, compose_dir):
        self.calls.append(("check_override",))

    def write_override(self, compose_dir, service_name, config):
        if self.foreign_once:
            self.foreign_once = False
            raise self.ds.ForeignOverrideError("/proj/compose.override.yaml")
        self.calls.append(("write_override", service_name, dict(config)))

    def persist_to_main(self, compose_dir, service_name, config):
        self.calls.append(("persist_to_main", service_name, dict(config)))

    def adopt_foreign_override(self, compose_dir):
        self.calls.append(("adopt",))

    def remove_share(self, compose_dir, service_name, folder):
        self.calls.append(("remove_share", service_name, folder))
        return True, None

    def reset_compose(self, compose_dir):
        self.calls.append(("reset",))
        return True, None

    def apply_compose(self, compose_dir):
        self.calls.append(("apply",))
        return True, None


def status(mode="rw", **kw):
    st = {"is_isolated": False, "memory_gb": 0, "memory_bytes": 0,
          "mounts": [], "mount_mode": mode, "inherited": False,
          "has_parent_mount": False, "hidden_subfolders": 0,
          "dest": "/data", "live_dest": None}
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
    asked, errors = [], []
    ds.messagebox.askyesno = lambda *a, **k: asked.append(a) or True
    ds.messagebox.showerror = lambda *a, **k: errors.append(a)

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
        container = backend.scan_containers()[0]
        mib, gib = ds.MIB, ds.GIB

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
        text = app.lbl_status.cget("text")
        assert "512 MB" in text and "Read-Write (1 subfolder(s) hidden)" in text, text
        assert app.dropdown_mount.get() == "Read-Write"
        assert app.toggle_ram.get() and app.toggle_network.get()
        assert state(app.btn_ram_plus) == "normal"      # limit active -> usable
        assert state(app.btn_remove) == "normal"
        config = app._collect_config()
        assert config["ram_limit_bytes"] == 512 * mib   # not rounded up to 1 GB
        assert "enable_network" not in config           # switch untouched
        T.ok("status line, exact RAM limit, untouched network switch")

        app._ram_increase()
        assert app.lbl_ram_value.cget("text") == "1 GB"
        config = app._collect_config()
        assert config["ram_limit_gb"] == 1 and config["ram_limit_bytes"] is None
        app._set_ram_stepper(1, exact_bytes=int(1.5 * gib))
        assert app.lbl_ram_value.cget("text") == "1.5 GB"
        app._ram_decrease()
        assert app.lbl_ram_value.cget("text") == "1 GB"
        app.toggle_network.deselect()
        assert app._collect_config()["enable_network"] is False
        T.ok("RAM stepper snaps to whole GB, flipped network switch is sent")

        # ── OK: one override write, then compose up, then close ──
        app._on_apply()
        names = [c[0] for c in backend.calls]
        assert names == ["write_override", "apply"], names
        sent = backend.calls[0][2]
        assert sent["mount_mode"] == "rw" and sent["enable_network"] is False
        assert quits == [True]
        T.ok("OK applies folder, RAM and network in one go")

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
        show(status("masked", live_dest="/media", dest="/media"))
        assert app.banner_new_mount.winfo_manager() == ""
        assert app.dropdown_mount.get() == "Hidden (masked)"
        assert app._collect_config()["new_dest"] == "/media"
        T.ok("new-folder banner, default mode, live container path passed on")

        # ── unmask / make permanent / remove share ──
        app._on_demask()
        sent = backend.calls[0][2]
        assert sent["mount_mode"] == "ro" and sent["reset_subtree"] is True
        show(status("ro"))
        app._on_persist()
        names = [c[0] for c in backend.calls]
        assert names == ["check_override", "persist_to_main",
                         "write_override", "apply"], names
        assert "survives a reset" in app.lbl_status.cget("text")
        show(status("ro"))
        app._on_remove()
        assert backend.calls[0] == ("remove_share", "app", str(folder))
        T.ok("unmask, make permanent, remove share call the backend correctly")

        # ── the project already has an override of its own ──
        show(status("rw"))
        asked.clear()
        backend.foreign_once = True
        app._on_apply()
        names = [c[0] for c in backend.calls]
        assert names == ["adopt", "write_override", "apply"], names
        assert len(asked) == 1 and ".docker_shell_override_bak" in asked[0][1]
        T.ok("foreign override: asks first, then sets it aside and continues")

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

        assert errors == [], errors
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
