# Docker-Shell

[![CI](https://github.com/nixxterger/Docker_shell/actions/workflows/ci.yml/badge.svg)](https://github.com/nixxterger/Docker_shell/actions/workflows/ci.yml)

**Control what a Docker container and local AI agents may do with your folders — straight from the file manager.**

Docker-Shell adds a small control panel to your file manager. Right-click a folder and change a running compose container's access without manually editing YAML.
Useful for local coding agents, automatic tools and experimental containers that should not have unrestricted access to your files.

<p align="center"><img src="assets/config-panel.png" width="480" alt="Docker-Shell configuration panel"></p>

Right-click a folder → *Docker Konfig* → pick a running compose container → configure:

| Feature | What it does |
|---|---|
| **Web / Network** | Toggle full network isolation (`network_mode: none`) for the whole project or the selected service |
| **Memory limit** | Cap the container's RAM in 1-GB steps |
| **Mount mode** | Read-Write · Read-Only · Hidden (masked) · Main folder only |
| **Add folders** | Folders not mounted yet can be added on the fly |
| **Unmask** | One click lifts all masks of the folder (hidden subfolders included) and sets it to read-only |
| **Make permanent / Remove share** | Persist a folder's config into the main compose file, or remove its mount entirely |
| **Settings** (⋯ menu) | Window position, UI size, language, add-folder naming, defaults, network scope, project reset |

### The masking trick

*Hidden (masked)* bind-mounts an empty **sacrificial folder** over the real
one inside the container. Your data stays physically on disk but becomes
invisible to the container — an effective guard against `rm -rf`, runaway
scripts and AI-agent hallucinations. *Main folder only* keeps the top level
readable while masking every first-level subdirectory individually (the
ones that exist when you apply; new ones are picked up by the next apply).

Masks are mounted read-only. All of them share the one sacrificial folder
(`~/.local/share/docker-shell/temp_leer`), so it has to stay empty — the
tool warns at startup if it is not.

### How changes are applied

```
file manager trigger
  → docker inspect, docker compose config   (scan + live status, ${VARS} resolved)
  → <compose>.override.<ext>                (regenerated from Docker-Shell's state)
  → docker compose config -q                (validated before the file is replaced)
  → docker compose up -d
```

Everything Docker-Shell sets lives in the **override file** next to your
compose file (`compose.override.yaml`, `docker-compose.override.yml`, …),
which Compose loads automatically. The file belongs to the tool: it keeps
its own state there (under `x-docker-shell`) and regenerates the rest from
that state on every change — so the settings of other folders and other
services of the same project stay in place. Delete the file, or use
**Reset project**, to return to your main compose file.

The **main compose file** is only edited by the two explicit actions *Make
permanent* and *Remove share*. A copy of the file from before the first
such edit is kept next to it as `.docker_shell_compose_bak`.

Good to know:

- Rewriting the main compose file drops comments and custom formatting
  (PyYAML). The values themselves are written back exactly as they were —
  `22:22`, `on`, `0440` or quoted strings are not reinterpreted.
- If the project already has an override file of its own, Docker-Shell asks
  before it moves that file to `.docker_shell_override_bak` (its settings
  stop applying until *Reset project* puts it back).
- Safety defaults: managed containers run with your UID/GID and get log
  rotation, unless the service sets `user:` / `logging:` itself. The UID
  mapping can be switched off in the settings.
- The network toggle and the RAM limit can also lift what the main compose
  file sets itself (a `network_mode: none`, a `networks:` list, a memory
  limit). That uses Compose's `!reset` tag and needs Docker Compose ≥ 2.24.
  If Compose rejects a change, the tool shows the error and leaves the
  existing override untouched.

## Requirements

- Linux, Python ≥ 3.9 with `tkinter` and `venv`
  (`sudo apt install python3-tk python3-venv`)
- Docker with Compose v2 (2.24 or newer recommended, see above), user in
  the `docker` group
- Supported compose file names: `compose.yaml`, `compose.yml`,
  `docker-compose.yml`, `docker-compose.yaml`

## Install

```bash
git clone https://github.com/nixxterger/Docker_shell.git
cd Docker_shell
bash setup.sh
```

Installs to `~/.local/share/docker-shell` (venv included), adds a
`docker-shell <folder>` CLI launcher and hooks into the file managers it
finds. GUI language follows the system locale (English default, German
built in, more via language files). Remove everything with
`bash uninstall.sh` (use *Reset project* in your projects first — files
inside compose projects are not touched by the uninstaller).

**Updating:** `git pull`, then run `bash setup.sh` again.

<details>
<summary>Upgrading from 1.3 or older</summary>

- Existing override files are taken over automatically with the next change.
- Network isolation is kept in the override file now. An isolation that an
  older version wrote into the main compose file is taken out again when
  you switch the network back on or reset the project.
- *Reset project* no longer restores the main compose file from its backup,
  so *Make permanent* really survives a reset.
- Older versions rewrote the main compose file when the network toggle was
  used and could change values on the way (an unquoted `22:22` port became
  `1342`, `on` became `true`). If you used the toggle, compare your compose
  file with `.docker_shell_compose_bak` in the project folder.
- Masks used to be writable. Check that the sacrificial folder
  (`~/.local/share/docker-shell/temp_leer`) is empty.

</details>

## File manager integrations

| File manager | Integration | Installed by setup.sh |
|---|---|---|
| Nemo (Mint/Cinnamon) | Right-click a folder → "Docker Konfig" | ✔ |
| Nautilus (GNOME) | Right-click → Scripts → "Docker Konfig" | ✔ |
| Dolphin (KDE) | Folder context menu → "Docker Config" | ✔ |
| Thunar (XFCE) | Custom action, see [integrations/thunar](integrations/thunar/README.md) | manual |
| Any / none | `docker-shell <folder>` from a terminal | ✔ |

## Settings

The ⋯ menu opens a settings dialog (stored in
`~/.config/docker-shell/config.yml` — the tool works fine without ever
opening it):

| Key | Values (default first) | Meaning |
|---|---|---|
| `window_position` | `pointer` / `center` | Where the window opens |
| `ui_scale` | `auto` / `small` / `medium` / `large` | Widget scaling |
| `language` | `auto` / `en` / `de` / `<code>` | UI language (`auto` = system locale) |
| `add_new_mode` | `host_path` / `preset` / `ask` | Container path when adding a new folder |
| `add_new_preset` | `/mnt/{name}` | Template for `preset` mode (`{name}` = folder name) |
| `new_mount_default` | `ro` / `rw` | Preselected mode for newly added folders |
| `network_scope` | `all` / `service` | Network toggle hits the whole project or only the selected service |
| `run_as_user` | `true` / `false` | Run managed containers with your UID/GID (never applied to services that set `user:` themselves) |
| `temp_leer` | path | Custom sacrificial folder (config file only, not in the dialog) |

The menu also offers **Reset project**: removes Docker-Shell's override
file, which reverts every setting that was not made permanent, and puts
back an override file of your own that was set aside. Changes made with
*Make permanent* or *Remove share* are part of the main compose file and
stay; to undo those, copy `.docker_shell_compose_bak` back over it.

**Custom languages:** drop a `lang/<code>.yml` file (English string →
translation, see `lang/TEMPLATE.yml.example`) next to the app or into
`~/.local/share/docker-shell/lang/`, then select the code in the settings.

## Tests

```bash
python3 tests/test_unit.py                     # backend logic — no Docker, no GUI
python3 tests/test_e2e.py                      # backend against throwaway alpine containers
xvfb-run -a python3 tests/test_gui_smoke.py    # real window, fake backend
xvfb-run -a python3 tests/test_gui_docker.py   # real window + real containers
```

The tests need PyYAML (`pip install PyYAML`). The two GUI tests also need
customtkinter and a display, and skip themselves otherwise; after
`setup.sh` the app's own interpreter has everything:
`~/.local/share/docker-shell/venv/bin/python tests/test_gui_smoke.py`.

⚠️ Hobby project maintained by one person. Use at your own risk (backups included by design).

## License

MIT
