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
from pathlib import Path

from _common import SANDBOX, Counter, cleanup, sh, skip

T = Counter()

proj = Path(SANDBOX) / "guiproj"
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
    errors = []
    ds.messagebox.askyesno = lambda *a, **k: True
    ds.messagebox.showerror = lambda *a, **k: errors.append(a)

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
        cid = sh(["docker", "compose", "ps", "-q", "app"], cwd=proj).stdout.strip()
        r = sh(["docker", "exec", cid] + cmd)
        return r.returncode, r.stdout.strip()

    try:
        r = sh(["docker", "compose", "up", "-d"], cwd=proj)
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

        # ── unmask, then reset ──
        app = open_panel(docs)
        app._on_demask()
        assert exec_in(["cat", "/documents/doc.txt"]) == (0, "doc-content")
        assert exec_in(["touch", "/documents/x"])[0] != 0
        assert "Read-Only" in app.lbl_status.cget("text")
        T.ok("unmask refreshes the panel and shows the folder read-only")

        app._on_reset_project()
        assert exec_in(["touch", "/documents/x"])[0] == 0
        assert not (proj / "compose.override.yaml").exists()
        assert "Read-Write" in app.lbl_status.cget("text")
        T.ok("reset project returns to the main compose file")

        assert errors == [], errors
        print(f"\nALL {T.passed} GUI+DOCKER TESTS PASSED")
        return 0
    finally:
        for app in apps:
            try:
                app.destroy()
            except Exception:
                pass
        sh(["docker", "compose", "down", "-v", "-t", "1"], cwd=proj)
        cleanup()


if __name__ == "__main__":
    sys.exit(main())
