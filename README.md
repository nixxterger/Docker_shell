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

A folder can reach a container in more than one way: mounted twice, or
once itself and once through a folder above it. Docker-Shell changes the
folder at **every** container path Compose resolves for it, and the status
line shows the most permissive one (`2 mount points`).

What masking does not do: it is not a sandbox. It covers the bind mounts
of the project as Compose resolves them. A container that is privileged,
has the Docker socket, or gets the folder through something that is not a
bind mount of this project (a named volume whose `device:` points into
it, another project) is outside Docker-Shell's view.

### How changes are applied

```
file manager trigger
  → docker inspect, docker compose config   (scan + live status, ${VARS} resolved)
  → lock the project folder                 (one Docker-Shell window at a time)
  → look at the running project again       (name, env file, compose files;
                                             still the container the window shows?)
  → new override (+ new main file)          (worked out from Docker-Shell's state)
  → docker compose -f … config              (exactly these files, checked together)
  → replace the files, docker compose -f … up -d   (the same files, named again)
  → on any failure: previous files back, docker compose up -d again
  → look at the container: is the folder treated as requested?
```

Everything Docker-Shell sets lives in the **override file** of the project,
which Compose loads automatically. Compose looks for
`compose.override.yml`, `compose.override.yaml`,
`docker-compose.override.yml` and `docker-compose.override.yaml` — in that
order, whatever the main file is called — and uses the first one it finds.
Docker-Shell uses that same file; a new one is named after the main
compose file. (With more than one override file in the folder Compose
ignores all but the first, so Docker-Shell refuses to change the project
until only one is left.)

The file belongs to the tool: it keeps its own state there (under
`x-docker-shell`) and regenerates the rest from that state on every change
— so the settings of other folders and other services of the same project
stay in place. Delete the file, or use **Reset project**, to return to
your main compose file.

The **main compose file** is only edited by the two explicit actions *Make
permanent* and *Remove share*. A copy of the file from before the first
such edit is kept next to it as `.docker_shell_compose_orig`.

A change is all or nothing: Compose checks the new files as the
configuration that will really be active before any of them is replaced,
and if the check or the following start fails, every file is put back as
it was and the project is started from them again. Check, start and undo
name the same compose files on the command line, so they cannot end up
reading different ones. A compose file that is a symlink stays a symlink
(it is written through the link). The undo is checked too: should a file
not be back as it was (a full disk, a read-only folder), the message names
it and the project is not started again.

A window acts for the project and the container it shows, nothing else.
If another project runs from the folder by now, or the container has been
recreated since the window read its status — by a second window, or by
your own `docker compose up` — nothing is changed; the panel shows the
current status and says so.

After a successful change the window looks at the container once more. If
the folder is not treated there as requested — a folder above it or a
mount Docker-Shell does not manage decides — or the container cannot be
read, it tells you instead of closing.

### Which projects can be changed

Docker-Shell works on projects that run from the **default compose file of
their folder** (plus its override file). It addresses the project the way
it is running — project name (`-p`), `--env-file` and the profiles of the
running services are taken from the containers' labels, afresh for every
change.

It refuses, with a message and before anything is written, when its files
would not reach the project:

- the containers were started with other compose files
  (`-f some-other.yml`),
- more than one Compose project runs from the same folder,
- the folder holds more than one override file,
- the env file the project was started with no longer exists (Compose
  would read the project differently without it),
- Docker does not answer the question which project runs from the folder
  (that is not the same as "none"),
- `COMPOSE_FILE` is set for the project (environment or `.env`). Compose
  then reads exactly the listed files instead of looking for the compose
  file and its override. Docker-Shell itself always names its files, but
  your own next `docker compose up` would follow the list: without the
  override in it the settings are silently gone, and with the override in
  it the project no longer starts once a reset has removed that file.

Good to know:

- Rewriting the main compose file drops comments and custom formatting
  (PyYAML). The values themselves are written back exactly as they were —
  `22:22`, `on`, `0440` or quoted strings are not reinterpreted.
- If the project already has an override file of its own, Docker-Shell asks
  before it moves that file to `.docker_shell_override_bak` (its settings
  stop applying until *Reset project* puts it back under its old name).
  *Reset project* never deletes an override file that is not provably
  Docker-Shell's.
- Folder names with `$` or `:` are mounted literally (`$` is escaped for
  Compose, `:` uses the long volume syntax).
- *Remove share* removes every mount of the folder and of its subfolders
  from the main compose file — also entries written with `${VARIABLES}` or
  relative paths — and checks the result. If the container would still
  reach the folder (an entry inherited through `extends` or `include`),
  it says so and changes nothing.
- *Unmask* also shows subfolders that the main compose file hides (after
  *Make permanent*). That part lives in the override: a reset returns to
  what the main file says.
- A folder can reach a container at more than one path: mounted twice in
  the main compose file, added through the tool at one path and written
  into the compose file at another, or below a mounted parent folder.
  Every such path is changed, and the status shows the most permissive
  one.
- Container paths are a matter of each service. A new folder is never
  mounted at a container path where the service already has another
  folder or a volume — pick another path (settings: *Adding new
  folders*) or remove the other share first.
- Safety defaults: managed containers run with your UID/GID and get log
  rotation, unless the service sets `user:` / `logging:` — itself or
  through `extends`. The UID mapping can be switched off in the settings.
- RAM limit and network belong to the whole service, not to the folder.
  OK only sends them when you changed them in that window, so a window
  that has been open for a while does not put old values back. *Make
  permanent* with "no limit" on a service that inherits a limit through
  `extends` writes `mem_limit: !reset null` into the main compose file.
- The network toggle and the RAM limit can also lift what the main compose
  file sets itself (a `network_mode: none`, a `networks:` list, a memory
  limit). That uses Compose's `!reset` tag and needs Docker Compose ≥ 2.24.
  If Compose rejects a change, the tool shows the error and leaves the
  project's files untouched.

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

The old versions left no reliable mark on what they wrote, so wherever
Docker-Shell cannot be sure it asks instead of guessing:

- **Override file.** An override that contains a mask or the tool's own
  key is taken over with the next change. One that only sets `user:` and
  log rotation looks exactly like something you could have written
  yourself — the tool asks whose file it is before it changes or removes
  it.
- **Network isolation** is kept in the override file now. If the main
  compose file still has a `network_mode: none` that the backup of the old
  version (`.docker_shell_compose_bak`) does not have, the tool asks when
  you switch the network on or reset the project whether to take it out.
  Say no if you added the line yourself. Without that old backup nothing
  in the main file is ever touched by a reset.
- **Masks used to be writable.** When you open a project that still has
  such masks, the tool offers to make them read-only (the containers are
  restarted). Until then they stay as they are. Check that the
  sacrificial folder (`~/.local/share/docker-shell/temp_leer`) is empty.
- **Folders hidden with *Make permanent*** are found again through the old
  backup file; the same dialog writes their path into the main compose
  file, after which the backup is no longer needed for that. If you
  deleted the backup earlier, such a folder is offered as a new one — put
  its original mount line back into the compose file by hand.
- *Reset project* no longer restores the main compose file from its backup,
  so *Make permanent* really survives a reset.
- Older versions rewrote the main compose file when the network toggle was
  used and could change values on the way (an unquoted `22:22` port became
  `1342`, `on` became `true`). If you used the toggle, compare your compose
  file with `.docker_shell_compose_bak` in the project folder.
- The backup of the main compose file is called `.docker_shell_compose_orig`
  from this version on; an existing `.docker_shell_compose_bak` keeps its
  role and no second copy is made.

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
stay; to undo those, copy `.docker_shell_compose_orig` back over it.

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
The Docker suites create their projects under a name that is new on every
run (`dstest-…`), pass that name explicitly (`-p`) and remove only those;
`COMPOSE_*` variables of your shell are ignored.

⚠️ Hobby project maintained by one person. Use at your own risk (backups included by design).

## License

MIT
