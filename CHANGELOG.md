# Changelog

## 1.4.0 — 2026-12-11

Bug-fix release after a full review of code and docs, and three
independent counter-reviews of the fixes. Update with `bash setup.sh`, then read
"Upgrading from 1.3 or older" in the README: where the tool cannot tell
what an older version left behind, it asks.

### Fixed

- **Settings of other folders got lost.** Reading the container's current
  mounts has failed since 1.0.0 (broken `docker inspect` template), so
  every OK rebuilt the override for the selected folder alone — a mask on
  another folder of the same container silently disappeared. The override
  is now generated from Docker-Shell's own state (kept in the override
  under `x-docker-shell`) instead of from the running container.
- **Settings of other services got lost.** The override was rewritten for
  the selected service only; masks and RAM limits of every other service
  of the project were dropped.
- **Masks were writable.** A container could write into the sacrificial
  folder, and those files then showed up in every hidden folder of every
  container. Masks are mounted read-only now, and the tool warns when the
  sacrificial folder is not empty.
- **`${VARIABLES}`, `.env` values and relative paths in volume sources**
  were not resolved. Such a folder counted as "not mounted", and hiding it
  put the mask at a different container path while the panel reported
  "Hidden". Paths are resolved by Compose itself now
  (`docker compose config`), with the running container's mounts as a
  fallback.
- **The override that was written was not always the one Compose loads.**
  Compose uses the first of `compose.override.yml`,
  `compose.override.yaml`, `docker-compose.override.yml`,
  `docker-compose.override.yaml` — whatever the main file is called. With
  `compose.yaml` next to `compose.override.yml` the tool wrote a second
  file that Compose ignored: the panel said "Hidden", the folder stayed
  writable. The file Compose loads is the one that is read and written
  now; a folder with several override files is refused.
- **The project was not addressed the way it runs.** Changes were applied
  with a bare `docker compose up -d`: a project started under another name
  (`-p`) got a second set of containers, an `--env-file` was dropped, and
  running services of a profile never received the change. Project name,
  env file and profiles are taken from the running containers now — looked
  at afresh for every change, not remembered from when the window opened —
  and every call names the compose files itself, so the files that are
  checked are the files that are started (a `COMPOSE_FILE` variable would
  otherwise replace them, override included). Refused before anything is
  written: projects started with other compose files (`-f`), a second
  project running from the same folder, an env file of the running project
  that no longer exists, a project with `COMPOSE_FILE` set (a fixed file
  list cannot follow an override that comes and goes), and a Docker that
  does not answer the question which project runs there — that is not the
  same as "none".
- **A folder mounted at several container paths was hidden at one of
  them** — and reported as hidden. Every path under which the container
  reaches the folder is changed now — whether it comes from the main
  compose file, from a folder added through the tool, from a mounted
  parent folder or only shows in the running container — and the status
  shows the most permissive of them.
- **A new folder could take over the container path of another share.**
  With the naming preset `/mnt/{name}` two folders of the same name got
  the same container path, and the second one silently replaced the first
  in the container. A container path at which the service already has
  another folder or a volume is refused now. Container paths are kept per
  service: what is `/work` in one service says nothing about the next.
- **Remove share could leave the access in place** when the entry in the
  main compose file used a `${VARIABLE}` for the container path or a
  relative source, or when a subfolder had a mount of its own. Entries are
  matched by the folder they really mount, and the result is checked: if
  the container would still reach the folder, nothing is changed.
- **A failed change could leave broken files behind.** *Make permanent*
  replaced the main compose file before the result was checked, an
  override set aside for the change stayed set aside when the change
  failed, and a check that timed out counted as passed. A change is all or
  nothing now: checked first, and on any failure — including a project
  that does not start — every file is put back and the project restarted
  from them. The undo itself is checked as well: if a file could not be
  put back, the message names it and the project is not started again.
- **Two windows on one project could overwrite each other's change** (the
  mask of the other folder was lost). Changes take a lock on the project
  folder.
- **Make permanent + Hidden** forgot where the folder belongs: it could not
  be shown again and was offered as a new folder. The real path is kept in
  the main compose file (`x-docker-shell`) now.
- **Make permanent did not survive "Reset project"**, although the button
  promised exactly that — the reset restored the main compose file from
  its backup. See "Changed".
- **Values in the main compose file changed when the tool rewrote it**
  (PyYAML's YAML 1.1 rules): `22:22` became `1342`, `on`/`yes` became
  `true`, `0440` became `288`, quotes were dropped. Values are written
  back exactly as they were read.
- **Network toggle:** switching the network back on deleted a
  `network_mode: none` the project had set itself; isolating a service
  that declares `networks:` produced a project that could not start; and
  OK re-applied the switch to every service even when it had not been
  touched.
- **Status of a folder with a hidden subfolder:** the folder itself was
  shown as "Hidden", and pressing OK then really hid it. The mode now
  comes from the folder's own mount; hidden subfolders are counted
  separately ("1 subfolder(s) hidden") and survive an OK on the parent.
- **Remove share on a subfolder** of a mounted folder reported success
  while the container kept its access through the parent mount. The
  button is disabled there now and says why.
- **RAM limit:** a `mem_limit` in the main compose file clashed with the
  limit written by the tool; a limit that is not a whole number of GB
  (e.g. 512 MB) was raised to 1 GB by merely pressing OK; "no limit"
  could not switch off a limit set in the main compose file; and every OK
  re-applied the limit the window showed, so a window that had been open
  for a while put back an old limit (or none) over the one set since. The
  limit is only sent when it was changed in that window. "No limit" made
  permanent also switches off a limit the service inherits through
  `extends` (written into the main compose file as `!reset`).
- An override file of your own was overwritten without asking. The tool
  now asks, moves it to `.docker_shell_override_bak`, and *Reset project*
  puts it back. A file that merely looks like one of an older Docker-Shell
  (`user:` plus log rotation — anyone may have written that) is asked
  about as well and never deleted by a reset on its own.
- *Unmask* did not reach subfolders hidden by the main compose file (after
  *Make permanent* with "Main folder only").
- Changing the RAM limit of one service through *Make permanent* changed
  every service that shared the value through a YAML anchor.
- `user:` and `logging:` set by the project were overridden by the safety
  defaults. What a service sets is read from the configuration Compose
  resolves now — at the time of the change, not when the window opened —
  so settings inherited through `extends` count as well: also an
  inherited memory limit, and an inherited profile (such a service was
  left out of the restart).
- When the status of a container could not be read, the panel kept the
  values of the container shown before and OK applied them. The actions
  are disabled in that case now.
- Folder names with `:` or `$` mounted something else: a colon broke the
  `source:target` entry, and `$NAME` was replaced by Compose (a folder
  `photos$HOLIDAY` became `photosAugust` with `HOLIDAY=August` in `.env`).
  `$` is escaped and paths with a colon use the long volume syntax now.
- A config file that is not a YAML mapping broke the start.
- `setup.sh`: a failed venv creation left a directory behind that made
  every later run fail; `lang/*.yaml` files were not installed; a missing
  `python3-venv` is reported up front.
- Docs: the override file is not always `docker-compose.override.yml`; the
  README describes which file is used, which projects can be changed, and
  what masking does not protect against.

### Changed

- **Network isolation lives in the override file.** The main compose file
  is no longer edited for it. A `network_mode: none` that 1.3 or older may
  have written into the main file is only taken out after asking (when the
  network is switched on or the project is reset) — the line could just as
  well be your own.
- **Reset project** removes the override only. Changes made with *Make
  permanent* / *Remove share* stay. The copy of the original main compose
  file is called `.docker_shell_compose_orig` now; a
  `.docker_shell_compose_bak` made by an older version keeps that role.
- Every change is checked by `docker compose config` — the new main file
  and the new override together, as they will be active — before a file
  is replaced, and compose files are written atomically. A compose file
  that is a symlink stays one: it is written through the link, and an
  undo puts the link back as it was.
- After a change the window looks at the container again. If the folder
  is not treated as requested there (a folder above it or a mount the
  tool does not manage decides), or the container cannot be read, it says
  so instead of closing.
- **A window acts only for the project and the container it shows.** If
  another project runs from the folder by now, or the container has been
  recreated since its status was read (another window, a restart by
  hand), nothing is changed: the panel shows the current status and says
  so.
- Masks created by 1.3 or older are writable. Opening such a project
  offers to make them read-only; that also notes in the main compose file
  which folder a permanent mask hides.
- OK on a folder keeps individually configured subfolders; *Unmask* clears
  them.
- Python ≥ 3.9 is required (3.8 was declared, but the code already used a
  3.9 API).

### Added

- Setting **Run container as your user** (`run_as_user`) to switch off the
  UID/GID mapping.
- Tests: unit tests without Docker (`tests/test_unit.py`), a GUI smoke test
  (`tests/test_gui_smoke.py`), a test that drives the real window against
  real containers (`tests/test_gui_docker.py`), and an extended E2E suite
  that checks the results inside the containers. CI runs all four on
  Python 3.9 and 3.12. The Docker suites use a project name that is new
  on every run, pass it explicitly (`-p`, so a `COMPOSE_PROJECT_NAME` of
  the calling shell cannot redirect them) and remove only their own
  containers and volumes.
- `lang/TEMPLATE.yml.example` lists every UI string (checked by a test).

## 1.3.0 — 2026-07-12

- **Orphaned-mask detection:** opening a container's config panel now warns
  when the project has mask entries whose host folders were deleted, and
  offers to remove them. Such entries previously made the container fail to
  start on its next recreate (Docker cannot create the mount point below a
  read-only parent mount).
- File manager integrations for **Nautilus** (script) and **Dolphin**
  (service menu), auto-installed by `setup.sh`; **Thunar** instructions in
  `integrations/thunar/`.
- `uninstall.sh`, `pyproject.toml`, GitHub Actions CI (syntax + E2E tests).
- Config panel polish and hover tooltips for every control (English and
  German).

## 1.2.0 — 2026-07-11

- **⋯ menu** on both panels with a settings dialog and **Reset project**
  (deletes the override, restores the main compose file from backup).
- Settings persisted to `~/.config/docker-shell/config.yml`: window
  position, UI scale, language, add-folder naming (host path / preset /
  ask), default mode for new folders (read-only by default), network
  toggle scope (all services / selected service only).
- Custom languages via `lang/<code>.yml` files.
- `x-docker-shell` mount mapping keeps folders added under a custom
  container path resolvable across masking.
- Esc closes the window.

## 1.1.0 — 2026-07-11

- **Make permanent:** writes a folder's mount config + RAM limit into the
  main compose file so it survives override deletion / reset.
- **Remove share:** deletes a folder's mount (incl. sub-masks) from both
  the main compose file and the override, with confirmation.
- Fix: folders covered by a parent mount no longer show the "not mounted"
  banner; the status reports the inherited mode instead.
- `docs/` is local-only (gitignored).

## 1.0.0 — 2026-07-11

Initial release: Nemo right-click integration, network isolation toggle,
RAM limit, mount modes (read-write / read-only / masked / main folder
only), unmask button, on-the-fly folder adoption, XDG paths, compose file
variant support, preflight checks, English/German UI, installer, E2E test
suite.
