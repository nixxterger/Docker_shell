# Changelog

## 1.4.0 — 2026-12-10

Bug-fix release after a full review of code and docs. Update with
`bash setup.sh`; existing override files are taken over automatically
(see "Upgrading from 1.3 or older" in the README).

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
  (e.g. 512 MB) was raised to 1 GB by merely pressing OK; and "no limit"
  could not switch off a limit set in the main compose file.
- An override file of your own was overwritten without asking. The tool
  now asks, moves it to `.docker_shell_override_bak`, and *Reset project*
  puts it back.
- `user:` and `logging:` set by the project itself were overridden by the
  safety defaults.
- When the status of a container could not be read, the panel kept the
  values of the container shown before and OK applied them. The actions
  are disabled in that case now.
- A container path with a `:` in it (typed into the "ask" dialog or coming
  from a folder name) was accepted and mounted something else. Such paths
  are refused with a message now.
- A config file that is not a YAML mapping broke the start.
- `setup.sh`: a failed venv creation left a directory behind that made
  every later run fail; `lang/*.yaml` files were not installed; a missing
  `python3-venv` is reported up front.
- Docs: the override file is named after the compose file
  (`compose.override.yaml`, …), not always `docker-compose.override.yml`.

### Changed

- **Network isolation lives in the override file.** The main compose file
  is no longer edited for it. An isolation written into the main file by
  1.3 or older is taken out again when the network is switched back on or
  the project is reset.
- **Reset project** removes the override only. Changes made with *Make
  permanent* / *Remove share* stay; the copy of the original main compose
  file remains available as `.docker_shell_compose_bak`.
- Every change is checked by `docker compose config` before the override
  is replaced, and compose files are written atomically.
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
  Python 3.9 and 3.12.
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
