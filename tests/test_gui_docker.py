#!/usr/bin/env python3
"""Real window + real Docker: click through the config panel and check the
result inside the container.

The other suites each fake one side (test_e2e.py has no GUI, the GUI smoke
test has no Docker). This one covers the seam between them — the place
where the "mask of another folder gets lost" bug of v1.0–1.3 lived.

Needs Docker, customtkinter and a display; skipped otherwise.
Headless:  xvfb-run -a python3 tests/test_gui_docker.py
"""

import shutil
import sys

from _common import (Counter, cleanup, compose, project_dir,
                     remove_project, sh, skip)

T = Counter()

proj = project_dir("gui")      # unique per run, and so is the project name
docs = proj / "documents"
code = proj / "code"


def main():
    if shutil.which("docker") is None or sh(["docker", "ps", "-q"]).returncode != 0:
        return skip("docker not available")
    try:
        import customtkinter  # noqa: F401
        import tkinter
    except ImportError as e:
        return skip(f"GUI toolkit not installed ({e})")

    from _common import load_app
    ds = load_app(stub_gui=False)
    errors, asked, warnings = [], [], []
    answers = {"yesnocancel": True}
    ds.messagebox.askyesno = lambda *a, **k: asked.append(a) or True
    ds.messagebox.askyesnocancel = (
        lambda *a, **k: asked.append(a) or answers["yesnocancel"])
    ds.messagebox.showerror = lambda *a, **k: errors.append(a)
    ds.messagebox.showwarning = lambda *a, **k: warnings.append(a)

    for d in (docs, code / "sub"):
        d.mkdir(parents=True)
    (docs / "doc.txt").write_text("doc-content")
    (code / "main.py").write_text("code-content")
    (proj / "compose.yaml").write_text(f"""services:
  app:
    image: alpine:latest
    command: sleep 3600
    stop_signal: SIGKILL
    volumes:
      - {docs}:/documents
      - {code}:/code
""")

    apps = []

    def open_panel(folder):
        """Start the app for a folder and open the container's panel."""
        app = ds.DockerShellApp(str(folder))
        apps.append(app)
        app.quit = lambda: None
        container = app._find_container("app", str(proj))
        assert container, "container not listed"
        app.show_config(container)
        app.update()
        return app

    def exec_in(cmd):
        cid = compose(proj, "ps", "-q", "app").stdout.strip()
        r = sh(["docker", "exec", cid] + cmd)
        return r.returncode, r.stdout.strip()

    def memory_limit():
        cid = compose(proj, "ps", "-q", "app").stdout.strip()
        return int(sh(["docker", "inspect", "--format",
                       "{{.HostConfig.Memory}}", cid]).stdout.strip())

    try:
        r = compose(proj, "up", "-d")
        assert r.returncode == 0, r.stderr
        try:
            app = open_panel(docs)
        except tkinter.TclError as e:
            return skip(f"no usable display ({e})")

        # ── hide the first folder ──
        assert "Read-Write" in app.lbl_status.cget("text")
        app.dropdown_mount.set("Hidden (masked)")
        app._on_apply()
        assert exec_in(["ls", "-A", "/documents"]) == (0, "")
        T.ok("hide a folder through the panel")

        # ── then configure a SECOND folder of the same container ──
        app = open_panel(code)
        assert "Read-Write" in app.lbl_status.cget("text")
        app.dropdown_mount.set("Read-Only")
        app.toggle_ram.select()
        app._on_ram_toggle()
        app._ram_increase()                      # 1 GB -> 2 GB
        app._on_apply()
        assert exec_in(["touch", "/code/x"])[0] != 0
        assert exec_in(["ls", "-A", "/documents"]) == (0, ""), \
            "the first folder's mask was lost"
        T.ok("OK on a second folder keeps the first folder hidden")

        # ── what the panel shows afterwards ──
        app = open_panel(docs)
        text = app.lbl_status.cget("text")
        assert "Hidden (masked)" in text and "2 GB" in text, text
        assert app.dropdown_mount.get() == "Hidden (masked)"
        assert app.banner_new_mount.winfo_manager() == ""
        app = open_panel(code / "sub")
        assert "Read-Only (inherited)" in app.lbl_status.cget("text")
        assert str(app.btn_remove.cget("state")) == "disabled"
        T.ok("status line reflects the real container state")

        # ── two windows: the older one must not put ITS RAM limit back ──
        older = open_panel(code)                 # shows 2 GB
        newer = open_panel(code)
        newer._ram_increase()                    # 2 GB -> 3 GB
        newer._on_apply()
        assert memory_limit() == 3 * ds.GIB
        older.dropdown_mount.set("Read-Write")   # only the folder is changed
        older._on_apply()
        # what the older window shows is out of date: nothing is applied,
        # it says so and shows the current status
        assert len(warnings) == 1 and "replaced" in warnings[0][1], warnings
        warnings.clear()
        assert exec_in(["touch", "/code/x"])[0] != 0
        assert "3 GB" in older.lbl_status.cget("text")
        older.dropdown_mount.set("Read-Write")
        older._on_apply()
        assert exec_in(["touch", "/code/x"])[0] == 0
        (code / "x").unlink()
        assert memory_limit() == 3 * ds.GIB, \
            "the older window reset the RAM limit"
        assert exec_in(["ls", "-A", "/documents"]) == (0, "")
        T.ok("an older window is told it is outdated; the RAM limit stays")

        # ── unmask, then reset ──
        app = open_panel(docs)
        app._on_demask()
        assert exec_in(["cat", "/documents/doc.txt"]) == (0, "doc-content")
        assert exec_in(["touch", "/documents/x"])[0] != 0
        assert "Read-Only" in app.lbl_status.cget("text")
        T.ok("unmask refreshes the panel and shows the folder read-only")

        app._on_reset_project()
        assert exec_in(["touch", "/documents/x"])[0] == 0
        (docs / "x").unlink()
        assert not (proj / "compose.override.yaml").exists()
        assert "Read-Write" in app.lbl_status.cget("text")
        T.ok("reset project returns to the main compose file")

        # ── make permanent: main file and override change in one step ──
        app = open_panel(docs)
        app.dropdown_mount.set("Read-Only")
        app._on_persist()
        assert exec_in(["touch", "/documents/x"])[0] != 0
        assert f"{docs}:/documents:ro" in (proj / "compose.yaml").read_text()
        assert "survives a reset" in app.lbl_status.cget("text")
        app._on_reset_project()
        assert exec_in(["touch", "/documents/x"])[0] != 0
        T.ok("make permanent through the panel survives the reset")

        # ── a change the container cannot start with ──
        before = {f.name: f.read_bytes() for f in proj.iterdir() if f.is_file()}
        app = open_panel(docs / "ghost")          # no such folder
        app.dropdown_mount.set("Hidden (masked)")
        app._on_apply()
        assert len(errors) == 1 and "was restored" in errors[0][1], errors
        errors.clear()
        assert {f.name: f.read_bytes() for f in proj.iterdir()
                if f.is_file()} == before
        assert exec_in(["cat", "/documents/doc.txt"]) == (0, "doc-content")
        T.ok("failed start: error shown, files and container as before")

        # ── an override that only looks like one of v1.3: the user decides ──
        app = open_panel(docs)
        lookalike = (f"services:\n  app:\n    user: '{app.backend.uid_gid}'\n"
                     "    logging:\n      driver: json-file\n      options:\n"
                     "        max-size: 10m\n        max-file: '3'\n")
        (proj / "compose.override.yaml").write_text(lookalike)
        asked.clear()
        answers["yesnocancel"] = None             # Cancel
        app.dropdown_mount.set("Hidden (masked)")
        app._on_apply()
        assert (proj / "compose.override.yaml").read_text() == lookalike
        answers["yesnocancel"] = False            # "it is mine"
        app._on_apply()
        assert exec_in(["ls", "-A", "/documents"]) == (0, "")
        assert (proj / ".docker_shell_override_bak").read_text() == lookalike
        assert any("cannot be told for sure" in a[1] for a in asked)
        app = open_panel(docs)
        app._on_reset_project()
        assert (proj / "compose.override.yaml").read_text() == lookalike
        assert exec_in(["cat", "/documents/doc.txt"]) == (0, "doc-content")
        T.ok("look-alike override: asked, set aside, given back by the reset")

        # every change above ended the way it was asked for
        assert errors == [] and warnings == [], (errors, warnings)
        print(f"\nALL {T.passed} GUI+DOCKER TESTS PASSED")
        return 0
    finally:
        for app in apps:
            try:
                app.destroy()
            except Exception:
                pass
        compose(proj, "down", "-v", "-t", "1")
        remove_project(proj.name)
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
