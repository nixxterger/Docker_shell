#!/usr/bin/env python3
"""Docker-Shell — lightweight Docker management from your file manager.

Right-click a folder -> configure how a running compose container may
access it: network isolation, RAM limit, read-only or masked mounts.
Masking bind-mounts an empty "sacrificial" folder over the real one, so
data stays physically present but invisible to the container (protects
against rm -rf and AI-agent hallucinations).

Everything is written to <compose>.override.yml, which Docker-Shell owns
and regenerates from its own state (kept in that file). The main compose
file is only edited by the explicit "Make permanent" and "Remove share"
actions; a copy of the original is kept next to it.
"""

import argparse
import json
import locale
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

__version__ = "1.4.0"

APP_TITLE = "Docker Konfig"

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger("docker-shell")


# ════════════════════════════════════════════════════════════════
#  i18n — English default, German via system locale
# ════════════════════════════════════════════════════════════════

def _detect_lang():
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var)
        if val:
            return val[:2].lower()
    try:
        return (locale.getlocale()[0] or "en")[:2].lower()
    except Exception:
        return "en"


_DE = {
    "customtkinter is not installed. Install it with: pip install customtkinter":
        "customtkinter ist nicht installiert. Installation: pip install customtkinter",
    "PyYAML is not installed. Install it with: pip install PyYAML":
        "PyYAML ist nicht installiert. Installation: pip install PyYAML",
    "Docker is not installed or not in PATH.":
        "Docker ist nicht installiert oder nicht im PATH.",
    "Cannot talk to the Docker daemon. Is it running and are you in the 'docker' group?":
        "Keine Verbindung zum Docker-Daemon. Läuft er, und bist du in der Gruppe 'docker'?",
    "Docker Compose v2 ('docker compose') is required but was not found.":
        "Docker Compose v2 ('docker compose') wird benötigt, wurde aber nicht gefunden.",
    "'{}' is not a valid folder.":
        "'{}' ist kein gültiger Ordner.",
    "Cannot create the mask folder '{}': {}":
        "Kann den Maskierungs-Ordner '{}' nicht erstellen: {}",
    "No compose file found in {}":
        "Keine Compose-Datei gefunden in {}",
    "folder to configure":
        "zu konfigurierender Ordner",
    # Panel 1
    "No running containers found.":
        "Keine laufenden Container gefunden.",
    "No compose project found":
        "Kein Compose-Projekt gefunden",
    "Folder not mounted here yet — selecting will add it":
        "Ordner hier noch nicht eingebunden — Auswahl nimmt ihn neu auf",
    "Close": "Schließen",
    # Panel 2
    "Back": "Zurück",
    "Status could not be read.":
        "Status konnte nicht gelesen werden.",
    "This folder is not mounted in the container yet.\n\"OK\" adds it with the selected mount mode.":
        "Dieser Ordner ist im Container noch nicht eingebunden.\n„OK“ nimmt ihn mit dem gewählten Mount-Modus neu auf.",
    "Web / Network": "Web / Netzwerk",
    "Memory limit (RAM)": "Speicherschutz (RAM-Limit)",
    "Mount mode": "Mount-Modus",
    "Read-Write": "Read-Write",
    "Read-Only": "Read-Only",
    "Hidden (masked)": "Temp versteckt",
    "Main folder only": "Nur Hauptordner",
    "Unmask": "Demaskieren",
    # Status header
    "Network": "Netzwerk",
    "Web": "Web",
    "Isolated": "Isoliert",
    "RAM limit": "RAM-Limit",
    "No limit": "Kein Limit",
    "Mount": "Mount",
    "Not mounted": "Nicht eingebunden",
    "inherited": "vererbt",
    "{} subfolder(s) hidden": "{} Unterordner versteckt",
    "Applied — container is restarting, use 'Back' to reload the status.":
        "Angewendet — Container startet neu, Status bitte über „Zurück“ neu laden.",
    # Persist / remove share
    "Make permanent": "Dauerhaft übernehmen",
    "Remove share": "Freigabe entfernen",
    "Remove the mount of\n{}\nfrom container '{}'?\n\nThe container will lose access to this folder.":
        "Die Einbindung von\n{}\naus Container '{}' entfernen?\n\nDer Container verliert den Zugriff auf diesen Ordner.",
    "Service '{}' not found in the compose file.":
        "Service '{}' nicht in der Compose-Datei gefunden.",
    "Saved to the main compose file — survives a reset now.":
        "In die Haupt-Compose übernommen — übersteht jetzt auch einen Reset.",
    "Make permanent failed:\n{}":
        "Dauerhaft übernehmen fehlgeschlagen:\n{}",
    "Remove share failed:\n{}":
        "Freigabe entfernen fehlgeschlagen:\n{}",
    "This folder is part of the mount of its parent folder ({}), so it has no share of its own to remove.\n\nUse \"Hidden (masked)\" to hide it, or remove the share of the parent folder.":
        "Dieser Ordner gehört zur Einbindung seines übergeordneten Ordners ({}) und hat keine eigene Freigabe, die sich entfernen ließe.\n\nMit „Temp versteckt“ lässt er sich verbergen – oder entferne die Freigabe des übergeordneten Ordners.",
    "Not available: this folder is part of its parent folder's mount. Use \"Hidden (masked)\" to hide it.":
        "Nicht verfügbar: Dieser Ordner gehört zur Einbindung seines übergeordneten Ordners. Mit „Temp versteckt“ lässt er sich verbergen.",
    # Existing override file of the user
    "This project already has an override file that Docker-Shell did not create:\n{}\n\nDocker-Shell needs an override file of its own. Move yours to\n{}\nand continue? Its settings stop applying until \"Reset project\" puts it back.":
        "Dieses Projekt hat bereits eine Override-Datei, die nicht von Docker-Shell stammt:\n{}\n\nDocker-Shell braucht eine eigene Override-Datei. Deine nach\n{}\nverschieben und fortfahren? Ihre Einstellungen gelten dann nicht mehr, bis „Projekt zurücksetzen“ sie wieder einsetzt.",
    # Menu / settings
    "Settings…": "Einstellungen…",
    "Reset project…": "Projekt zurücksetzen…",
    "Reset project": "Projekt zurücksetzen",
    "Reset project '{}'?\n\nDocker-Shell's override file is removed: every setting that was not made permanent is reverted. Changes made with \"Make permanent\" or \"Remove share\" are part of the main compose file and stay.":
        "Projekt '{}' zurücksetzen?\n\nDie Override-Datei von Docker-Shell wird entfernt: Alle Einstellungen, die nicht dauerhaft übernommen wurden, werden rückgängig gemacht. Änderungen über „Dauerhaft übernehmen“ oder „Freigabe entfernen“ stehen in der Haupt-Compose und bleiben.",
    "Settings": "Einstellungen",
    "Window position": "Fensterposition",
    "At mouse pointer": "Am Mauszeiger",
    "Centered": "Zentriert",
    "UI size": "Darstellungsgröße",
    "Auto": "Auto",
    "Small": "Klein",
    "Medium": "Mittel",
    "Large": "Groß",
    "Language": "Sprache",
    "System language": "Systemsprache",
    "Adding new folders": "Neue Ordner aufnehmen",
    "Use full host path": "Voller Host-Pfad",
    "Use naming preset": "Namens-Schema",
    "Ask every time": "Jedes Mal fragen",
    "Naming preset ({name} = folder name)":
        "Namens-Schema ({name} = Ordnername)",
    "Default mode for new folders": "Standard-Modus für neue Ordner",
    "Network toggle affects": "Netzwerk-Schalter wirkt auf",
    "All services in the project": "Alle Services des Projekts",
    "Selected service only": "Nur den gewählten Service",
    "Run container as your user": "Container als dein Benutzer starten",
    "Yes": "Ja",
    "No": "Nein",
    "Save": "Speichern",
    "Cancel": "Abbrechen",
    "Some settings take effect after reopening the tool.":
        "Einige Einstellungen greifen erst beim nächsten Öffnen des Tools.",
    "Container path for this folder:":
        "Container-Pfad für diesen Ordner:",
    # Tooltips
    "On: the container has network/internet access. Off: full isolation (network_mode: none).":
        "An: Der Container hat Netzwerk-/Internetzugriff. Aus: vollständige Isolation (network_mode: none).",
    "Limit the container's RAM. Off = no limit.":
        "Begrenzt den Arbeitsspeicher des Containers. Aus = kein Limit.",
    "RAM limit in 1-GB steps (minimum 1 GB).":
        "RAM-Limit in 1-GB-Schritten (Minimum 1 GB).",
    "Read-Write: full access.\nRead-Only: no writes.\nHidden (masked): an empty read-only folder is mounted over this one — data stays on disk but is invisible in the container.\nMain folder only: top level read-only, every subfolder masked.":
        "Read-Write: voller Zugriff.\nRead-Only: kein Schreiben.\nTemp versteckt: ein leerer, schreibgeschützter Ordner wird über diesen gemountet — Daten bleiben auf der Platte, sind im Container aber unsichtbar.\nNur Hauptordner: oberste Ebene Read-Only, jeder Unterordner maskiert.",
    "Lift all masks of this folder and set everything back to Read-Only.":
        "Hebt alle Maskierungen dieses Ordners auf und setzt alles zurück auf Read-Only.",
    "Apply the selected configuration (override file + project restart) and close.":
        "Wendet die gewählte Konfiguration an (Override-Datei + Projekt-Neustart) und schließt das Fenster.",
    "Also write this folder's configuration into the main compose file — survives override deletion and 'Reset project'.":
        "Schreibt die Konfiguration dieses Ordners zusätzlich in die Haupt-Compose — übersteht Override-Löschung und „Projekt zurücksetzen“.",
    "Remove this folder's mount from the main compose file and the override — the container loses access.":
        "Entfernt die Einbindung dieses Ordners aus Haupt-Compose und Override — der Container verliert den Zugriff.",
    "Settings and project reset.":
        "Einstellungen und Projekt-Reset.",
    # Orphaned masks
    "Orphaned masks": "Verwaiste Maskierungen",
    "This project has masks whose host folders no longer exist:\n\n{}\n\nRemove these mask entries now? Otherwise the container may fail to start after the next restart.":
        "In diesem Projekt gibt es Maskierungen, deren Host-Ordner nicht mehr existieren:\n\n{}\n\nDiese Masken-Einträge jetzt entfernen? Andernfalls kann der Container beim nächsten Neustart nicht mehr starten.",
    # Errors
    "Error": "Fehler",
    "docker compose up failed (rc={}):\n{}":
        "docker compose up fehlgeschlagen (rc={}):\n{}",
    "Apply failed:\n{}":
        "Anwendung fehlgeschlagen:\n{}",
    "Unmask failed:\n{}":
        "Demaskieren fehlgeschlagen:\n{}",
    "Reset failed: {}":
        "Reset fehlgeschlagen: {}",
    "Timeout after {}s":
        "Timeout nach {}s",
    "Compose rejects this configuration:\n{}":
        "Compose lehnt diese Konfiguration ab:\n{}",
    "This path cannot be used for a mount (it must be absolute and must not contain ':'):\n{}":
        "Dieser Pfad kann nicht eingebunden werden (er muss absolut sein und darf kein ':' enthalten):\n{}",
    "The mask folder is not empty — its contents are visible in every hidden folder:\n{}":
        "Der Maskierungs-Ordner ist nicht leer – sein Inhalt ist in jedem versteckten Ordner sichtbar:\n{}",
    "Docker command not found. Is Docker installed?":
        "Docker-Befehl nicht gefunden. Ist Docker installiert?",
}

_LANG = _detect_lang()


def tr(text):
    """Translate a UI string (English key -> selected language)."""
    table = globals().get("_TABLES", {}).get(_LANG)
    if table is None and _LANG == "de":
        table = _DE
    return table.get(text, text) if table else text


def _notify(msg):
    """Best-effort desktop notification (visible even without a terminal)."""
    try:
        subprocess.run(["notify-send", APP_TITLE, msg], timeout=5)
    except Exception:
        pass


try:
    import yaml
except ImportError:
    _msg = tr("PyYAML is not installed. Install it with: pip install PyYAML")
    print(_msg)
    _notify(_msg)
    sys.exit(1)

try:
    import customtkinter as ctk
    from tkinter import messagebox
except ImportError:
    _msg = tr("customtkinter is not installed. Install it with: pip install customtkinter")
    print(_msg)
    _notify(_msg)
    sys.exit(1)


# ════════════════════════════════════════════════════════════════
#  Configuration — XDG paths, optional config file
# ════════════════════════════════════════════════════════════════

def _xdg(env_var, fallback):
    base = os.environ.get(env_var)
    return Path(base) if base else Path.home() / fallback


DATA_DIR = _xdg("XDG_DATA_HOME", ".local/share") / "docker-shell"
CONFIG_FILE = _xdg("XDG_CONFIG_HOME", ".config") / "docker-shell" / "config.yml"


def _load_config():
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict):
                return data
    except (OSError, yaml.YAMLError) as e:
        log.warning("Cannot read config %s: %s", CONFIG_FILE, e)
    return {}


_CFG = _load_config()


def cfg(key, default=None):
    """Read a config value (settings dialog writes into _CFG + config.yml)."""
    return _CFG.get(key, default)


def save_config():
    """Persist the current settings to the config file."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        yaml.dump(_CFG, f, default_flow_style=False, allow_unicode=True)
    log.info("Config saved: %s", CONFIG_FILE)


# ── Language tables: built-in de/en + external lang/*.yml files ──

def _load_lang_tables():
    """Built-in tables plus external ones from lang/ directories.
    A file lang/fr.yml with 'English key: translation' pairs adds French."""
    tables = {"de": dict(_DE)}
    for d in (Path(__file__).resolve().parent / "lang", DATA_DIR / "lang"):
        if not d.is_dir():
            continue
        for f in sorted(list(d.glob("*.yml")) + list(d.glob("*.yaml"))):
            code = f.stem.lower()
            try:
                data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                if isinstance(data, dict):
                    tables[code] = {**tables.get(code, {}), **data}
            except (OSError, yaml.YAMLError) as e:
                log.warning("Cannot read language file %s: %s", f, e)
    return tables


_TABLES = _load_lang_tables()
_lang_cfg = str(cfg("language", "auto")).lower()
if _lang_cfg and _lang_cfg != "auto":
    _LANG = _lang_cfg


def available_languages():
    """Language codes selectable in the settings ('en' = built-in default)."""
    return sorted({"en"} | set(_TABLES.keys()))


# The empty "sacrificial" folder that gets bind-mounted over masked paths.
TEMP_LEER = str(Path(os.path.expanduser(
    str(_CFG.get("temp_leer", DATA_DIR / "temp_leer")))))
_TEMP_REAL = os.path.realpath(TEMP_LEER)


def is_mask_source(path):
    """Is this mount source the sacrificial folder?"""
    path = str(path or "")
    if not path:
        return False
    return path == TEMP_LEER or os.path.realpath(path) == _TEMP_REAL


def default_new_dest(target_folder):
    """Container path for a folder that is added for the first time,
    according to the configured naming behavior ('ask' is handled in the
    UI before this fallback is reached)."""
    if cfg("add_new_mode", "host_path") == "preset":
        template = str(cfg("add_new_preset", "/mnt/{name}"))
        try:
            dest = template.format(name=Path(str(target_folder)).name)
            if dest.startswith("/"):
                return dest
        except (KeyError, IndexError, ValueError):
            pass
        log.warning("Invalid naming preset %r — falling back to host path",
                    template)
    return str(Path(str(target_folder)).resolve())


# Compose file names, in lookup order (compose spec first, legacy second)
COMPOSE_NAMES = ("compose.yaml", "compose.yml",
                 "docker-compose.yml", "docker-compose.yaml")


def find_compose_file(compose_dir):
    """Locate the main compose file in a project directory."""
    for name in COMPOSE_NAMES:
        p = Path(compose_dir) / name
        if p.is_file():
            return p
    return None


def override_path_for(compose_file):
    """Matching override file name (compose.yaml -> compose.override.yaml)."""
    base = Path(compose_file)
    return base.with_name(f"{base.stem}.override{base.suffix}")


# ════════════════════════════════════════════════════════════════
#  YAML — reading and writing compose files without changing them
# ════════════════════════════════════════════════════════════════
#
# PyYAML implements YAML 1.1: an unquoted ``22:22`` is the sexagesimal
# integer 1342, ``on``/``yes`` are booleans, ``0440`` is octal. Compose
# reads the same text differently, so loading a compose file with the
# stock loader and dumping it again silently changes port mappings and
# environment values.
#
# The loader below therefore keeps every plain scalar that is not an
# unmistakable integer, ``true``/``false`` or null as *text* and remembers
# that it was written without quotes (_Plain). The dumper writes _Plain
# values back without quotes and quotes every other string that could be
# mistaken for a number, boolean or null. Result: Compose sees exactly
# the values it saw before; only comments and layout are lost.

class _Plain(str):
    """A scalar that was written without quotes and is kept as text."""


class _Reset:
    """Compose's ``!reset`` tag: drop a value inherited from the main file."""

    def __repr__(self):
        return "!reset"


RESET = _Reset()

_TAG_STR = "tag:yaml.org,2002:str"
_STOCK_RESOLVER = yaml.resolver.Resolver()


class _ComposeLoader(yaml.SafeLoader):
    """SafeLoader that does not reinterpret compose values (see above)."""


class _ComposeDumper(yaml.SafeDumper):
    """Counterpart of _ComposeLoader."""

    def ignore_aliases(self, data):
        return True


def _looks_typed(text):
    """Could this text be read as something other than a string by a YAML
    1.1 or 1.2 parser when written without quotes?"""
    if not text or text[0] in "-+.0123456789~":
        return True
    return _STOCK_RESOLVER.resolve(
        yaml.ScalarNode, text, (True, False)) != _TAG_STR


def _construct_str(loader, node):
    value = loader.construct_scalar(node)
    return _Plain(value) if node.style is None else value


def _represent_str(dumper, data):
    if "\n" in data:
        return dumper.represent_scalar(_TAG_STR, data, style="|")
    if _looks_typed(data):
        return dumper.represent_scalar(_TAG_STR, data, style="'")
    return dumper.represent_scalar(_TAG_STR, data)


def _setup_compose_yaml():
    keep = ("tag:yaml.org,2002:null", "tag:yaml.org,2002:merge")
    base = {}
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items():
        kept = [(tag, rx) for tag, rx in resolvers if tag in keep]
        if kept:
            base[first] = kept
    for cls in (_ComposeLoader, _ComposeDumper):
        cls.yaml_implicit_resolvers = {k: list(v) for k, v in base.items()}
        cls.add_implicit_resolver(
            "tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"),
            list("tf"))
        cls.add_implicit_resolver(
            "tag:yaml.org,2002:int", re.compile(r"^-?(?:0|[1-9][0-9]*)$"),
            list("-0123456789"))
    _ComposeLoader.add_constructor(_TAG_STR, _construct_str)
    _ComposeLoader.add_constructor("!reset", lambda loader, node: RESET)
    _ComposeDumper.add_representer(str, _represent_str)
    _ComposeDumper.add_representer(
        _Plain, lambda d, data: d.represent_scalar(_TAG_STR, str(data)))
    _ComposeDumper.add_representer(
        _Reset, lambda d, data: d.represent_scalar("!reset", "null"))
    _ComposeDumper.add_representer(
        type(None),
        lambda d, data: d.represent_scalar("tag:yaml.org,2002:null", ""))


_setup_compose_yaml()


def load_compose_yaml(path):
    """Parse a compose/override file ({} if empty)."""
    with open(path, encoding="utf-8") as f:
        data = yaml.load(f, Loader=_ComposeLoader)  # noqa: S506 (SafeLoader)
    return data if isinstance(data, dict) else {}


def dump_compose_yaml(data):
    return yaml.dump(data, Dumper=_ComposeDumper, default_flow_style=False,
                     sort_keys=False, allow_unicode=True, width=4096)


def _write_atomic(path, text):
    """Replace a file in one step, so a crash never leaves it half-written."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if path.exists():
            shutil.copymode(str(path), tmp)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ════════════════════════════════════════════════════════════════
#  Backend — all Docker operations via CLI (subprocess)
# ════════════════════════════════════════════════════════════════

GIB = 1024 ** 3
MIB = 1024 ** 2

MOUNT_MODE_IDS = ("rw", "ro", "masked", "main_only")

# Top-level key in the override (tool state) and in the main compose file
# (container paths of folders that were made permanently hidden).
STATE_KEY = "x-docker-shell"
STATE_VERSION = 2

OVERRIDE_HEADER = (
    "# Generated by Docker-Shell — do not edit by hand, changes are overwritten.\n"
    "# \"Reset project\" in the tool (or deleting this file) returns the\n"
    "# project to its main compose file.\n")


def _logging_default():
    return {"driver": "json-file",
            "options": {"max-size": "10m", "max-file": "3"}}


def _norm_dest(dest):
    """Normalized container path (no trailing slash, '/' stays '/')."""
    return str(dest or "").strip().rstrip("/") or "/"


def _is_under(dest, parent):
    """Is the container path `dest` strictly below `parent`?"""
    return dest != parent and dest.startswith(parent.rstrip("/") + "/")


def format_memory(num_bytes):
    """Compose memory value for a byte count (2G, 512M, plain bytes)."""
    if num_bytes % GIB == 0:
        return f"{num_bytes // GIB}G"
    if num_bytes % MIB == 0:
        return f"{num_bytes // MIB}M"
    return str(num_bytes)


class ForeignOverrideError(Exception):
    """The project has an override file that Docker-Shell did not write.

    Docker-Shell owns its override file completely (it is regenerated on
    every change), so an existing file of the user must be set aside
    first — and only after asking."""

    def __init__(self, path):
        super().__init__(str(path))
        self.path = Path(path)


class DockerBackend:
    """All Docker operations via CLI. No docker-py needed.

    What Docker-Shell manages for a project is kept as *state* inside the
    override file (top-level key ``x-docker-shell``): per service the
    configured folders with their mode, the RAM limit and the network
    isolation. The ``services:`` part of the override is rendered from that
    state on every change. Because Compose merges volumes by container
    path, only the managed folders need to appear there — everything else
    keeps coming from the main compose file untouched.
    """

    def __init__(self):
        self.uid_gid = f"{os.getuid()}:{os.getgid()}"
        self._volume_cache = {}

    # ── Helpers ────────────────────────────────────────────────

    @staticmethod
    def _run(cmd, timeout=30, cwd=None):
        """subprocess.run wrapper -> (stdout_str, stderr_str, returncode)"""
        try:
            r = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=timeout, cwd=cwd,
            )
            return r.stdout.strip(), r.stderr.strip(), r.returncode
        except subprocess.TimeoutExpired:
            return "", tr("Timeout after {}s").format(timeout), -1
        except FileNotFoundError:
            return "", tr("Docker command not found. Is Docker installed?"), -2

    @staticmethod
    def _backup_path(compose_dir):
        """Copy of the main compose file from before Docker-Shell first
        rewrote it."""
        return Path(compose_dir) / ".docker_shell_compose_bak"

    @staticmethod
    def override_backup_path(compose_dir):
        """Where an override file of the user is kept while Docker-Shell's
        own override is in place."""
        return Path(compose_dir) / ".docker_shell_override_bak"

    @staticmethod
    def _require_compose_file(compose_dir):
        path = find_compose_file(compose_dir)
        if not path:
            raise FileNotFoundError(
                tr("No compose file found in {}").format(compose_dir))
        return path

    # ── Main compose file (read side) ──────────────────────────

    def _main_raw(self, compose_dir):
        """Parsed main compose file ({} if missing or unreadable)."""
        path = find_compose_file(compose_dir)
        if not path:
            return {}
        try:
            return load_compose_yaml(path)
        except (OSError, yaml.YAMLError) as e:
            log.warning("Cannot read %s: %s", path, e)
            return {}

    def _main_services(self, compose_dir):
        """{service name: config dict} as written in the main compose file."""
        services = self._main_raw(compose_dir).get("services")
        if not isinstance(services, dict):
            return {}
        return {str(name): (conf if isinstance(conf, dict) else {})
                for name, conf in services.items()}

    def _main_mapping(self, compose_dir, service_name):
        """host folder -> container path of folders that were made
        permanently hidden. The main compose file mounts the sacrificial
        folder at those paths, so the real folder is not visible in its
        volumes list any more and has to be remembered separately."""
        meta = self._main_raw(compose_dir).get(STATE_KEY)
        masked = meta.get("masked") if isinstance(meta, dict) else None
        entries = masked.get(service_name) if isinstance(masked, dict) else None
        if not isinstance(entries, dict):
            return {}
        return {str(h): _norm_dest(d) for h, d in entries.items()}

    @staticmethod
    def _vol_src_dest(vol):
        """(source, dest) of a compose volume entry (short or long syntax)."""
        if isinstance(vol, str):
            parts = vol.split(":")
            return parts[0], parts[1] if len(parts) > 1 else ""
        if isinstance(vol, dict):
            return str(vol.get("source") or ""), str(vol.get("target") or "")
        return "", ""

    @staticmethod
    def _vol_is_ro(vol):
        if isinstance(vol, str):
            parts = vol.split(":")
            return len(parts) > 2 and "ro" in parts[2].split(",")
        if isinstance(vol, dict):
            return str(vol.get("read_only")).lower() in ("true", "yes", "on", "1")
        return False

    @staticmethod
    def _file_stamp(path):
        try:
            st = Path(path).stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _resolved_volumes(self, compose_dir, path):
        """Bind mounts of the main compose file as Compose itself resolves
        them (`docker compose config`): ${VARIABLES}, .env, ~ and relative
        paths come out exactly as at runtime. None if Compose cannot tell."""
        key = str(path)
        stamp = (self._file_stamp(path),
                 self._file_stamp(Path(compose_dir) / ".env"))
        cached = self._volume_cache.get(key)
        if cached and cached[0] == stamp:
            return cached[1]

        out, err, rc = self._run(
            ["docker", "compose", "-f", str(path), "config",
             "--format", "json"],
            timeout=30, cwd=str(compose_dir))
        result = None
        if rc == 0:
            try:
                services = json.loads(out).get("services") or {}
                result = []
                for sname, sconf in services.items():
                    for vol in (sconf or {}).get("volumes") or []:
                        if (isinstance(vol, dict)
                                and vol.get("type") == "bind"
                                and vol.get("source") and vol.get("target")):
                            result.append((
                                sname,
                                str(Path(vol["source"]).resolve()),
                                _norm_dest(vol["target"])))
            except (ValueError, AttributeError, TypeError, OSError):
                result = None
        elif rc != -2:
            log.warning("docker compose config failed for %s: %s", path,
                        (err.splitlines() or [str(rc)])[-1])
        self._volume_cache[key] = (stamp, result)
        return result

    def _parsed_volumes(self, compose_dir, path):
        """Fallback for _resolved_volumes: read the bind mounts straight from
        the file. Entries that need variable interpolation are skipped."""
        result = []
        for sname, sconf in self._main_services(compose_dir).items():
            for vol in sconf.get("volumes") or []:
                if isinstance(vol, dict) and vol.get("type") not in (None, "bind"):
                    continue
                src, dest = self._vol_src_dest(vol)
                if not src or not dest or "$" in src:
                    continue
                src = os.path.expanduser(src)
                if not os.path.isabs(src):
                    if not src.startswith("."):
                        continue  # named volume, no host path
                    src = str(Path(compose_dir) / src)
                try:
                    result.append((sname, str(Path(src).resolve()),
                                   _norm_dest(dest)))
                except OSError:
                    continue
        return result

    def _compose_volumes(self, compose_dir, service_name=None, quick=False):
        """Bind-mount entries (host_src, container_dest) of the MAIN compose
        file only (never the override). service_name=None -> all services.

        quick=True skips the call to Compose and reads the file directly —
        good enough for the container list, where one `docker compose
        config` per running project would make the window open slowly."""
        path = find_compose_file(compose_dir)
        if not path:
            log.warning("No compose file in %s", compose_dir)
            return []
        volumes = None if quick else self._resolved_volumes(compose_dir, path)
        if volumes is None:
            volumes = self._parsed_volumes(compose_dir, path)
        return [(src, dest) for sname, src, dest in volumes
                if service_name is None or sname == service_name]

    # ── Container path resolution ──────────────────────────────

    @staticmethod
    def _match_dest(candidates, target):
        """Container path of the host folder `target`, given (host, dest)
        pairs: an exact host match wins, otherwise the deepest host folder
        that contains the target."""
        best = None
        for src, dest in candidates:
            if not src:
                continue
            src_path = Path(src)
            dest = _norm_dest(dest)
            if target == src_path:
                return dest
            try:
                rel = target.relative_to(src_path)
            except ValueError:
                continue
            depth = len(src_path.parts)
            if best is None or depth > best[0]:
                best = (depth, f"{dest.rstrip('/')}/{rel.as_posix()}")
        return best[1] if best else None

    def resolve_container_dest(self, compose_dir, service_name, host_folder,
                               quick=False):
        """Container path of the host folder according to the main compose
        file (also for subpaths of a mounted volume). None if unknown.

        Deliberately NOT from docker inspect: while a folder is masked, the
        live mount points to the sacrificial folder and the mapping would
        be lost. The main compose file stays stable."""
        target = Path(str(host_folder)).resolve()
        candidates = [
            (src, dest)
            for src, dest in self._compose_volumes(compose_dir, service_name,
                                                   quick=quick)
            if not is_mask_source(src)]
        candidates += list(self._main_mapping(compose_dir, service_name).items())
        return self._match_dest(candidates, target)

    @classmethod
    def _state_dest(cls, state, service_name, target):
        """Container path of a folder Docker-Shell manages itself (state in
        the override) — this is what keeps folders that are not in the main
        compose file resolvable while they are masked."""
        svc = state["services"].get(service_name) or {}
        candidates = [(info.get("host"), dest)
                      for dest, info in (svc.get("folders") or {}).items()]
        candidates += list(state["mounts"].items())
        return cls._match_dest(candidates, target)

    def resolve_dest_any(self, compose_dir, service_name, host_folder,
                         quick=False):
        """Container path of the host folder: main compose first, then the
        folders managed by Docker-Shell. None if unknown."""
        target = Path(str(host_folder)).resolve()
        return (self.resolve_container_dest(compose_dir, service_name, target,
                                            quick=quick)
                or self._state_dest(self._read_state(compose_dir),
                                    service_name, target))

    @staticmethod
    def _live_dest(mounts, target):
        """Container path under which the host folder is bind-mounted in the
        running container right now (docker inspect), or None. Last resort
        for mounts the compose file does not explain; the sacrificial
        folder never counts."""
        best = None
        for m in mounts or []:
            if m.get("Type") not in (None, "bind"):
                continue
            src = m.get("Source") or ""
            if not src or is_mask_source(src):
                continue
            try:
                src_path = Path(src).resolve()
                rel = target.relative_to(src_path)
            except (ValueError, OSError):
                continue
            depth = len(src_path.parts)
            if best is None or depth > best[0]:
                dest = _norm_dest(m.get("Destination"))
                if rel.as_posix() != ".":
                    dest = f"{dest.rstrip('/')}/{rel.as_posix()}"
                best = (depth, dest)
        return best[1] if best else None

    # ── State (stored in the override file) ────────────────────

    @staticmethod
    def _empty_state():
        return {"mounts": {}, "services": {}}

    def _read_override(self, compose_dir):
        """(path, parsed dict) of the override file, or (None, {})."""
        base = find_compose_file(compose_dir)
        if not base:
            return None, {}
        ov_path = override_path_for(base)
        if not ov_path.exists():
            return ov_path, {}
        return ov_path, load_compose_yaml(ov_path)

    @staticmethod
    def _is_legacy_override(data):
        """Was this override written by Docker-Shell <= 1.3 (which did not
        always leave its x-docker-shell marker)? Those files hold exactly
        the keys the tool generated, with its fixed logging block."""
        services = data.get("services")
        if not isinstance(services, dict) or not services:
            return False
        if not set(data) <= {"services", STATE_KEY}:
            return False
        for conf in services.values():
            if not isinstance(conf, dict):
                return False
            if not set(conf) <= {"user", "logging", "volumes", "deploy"}:
                return False
            if "user" not in conf or conf.get("logging") != _logging_default():
                return False
        return True

    def _classify_override(self, data):
        """'empty' | 'current' | 'legacy' | 'foreign'"""
        if not data:
            return "empty"
        meta = data.get(STATE_KEY)
        if isinstance(meta, dict) and isinstance(meta.get("version"), int) \
                and meta["version"] >= STATE_VERSION:
            return "current"
        if self._is_legacy_override(data):
            return "legacy"
        return "foreign"

    def _load_state(self, compose_dir):
        """State of the project. Raises ForeignOverrideError if there is an
        override file that Docker-Shell did not write."""
        base = find_compose_file(compose_dir)
        if not base:
            return self._empty_state()
        ov_path = override_path_for(base)
        if not ov_path.exists():
            return self._empty_state()
        try:
            data = load_compose_yaml(ov_path)
        except (OSError, yaml.YAMLError) as e:
            log.warning("Cannot read %s: %s", ov_path, e)
            raise ForeignOverrideError(ov_path) from e
        kind = self._classify_override(data)
        if kind == "current":
            return self._state_from_meta(data[STATE_KEY])
        if kind == "legacy":
            return self._migrate_legacy(compose_dir, data)
        if kind == "foreign":
            raise ForeignOverrideError(ov_path)
        return self._empty_state()

    def _read_state(self, compose_dir):
        """_load_state for read-only use: a foreign override simply means
        'nothing managed yet'."""
        try:
            return self._load_state(compose_dir)
        except ForeignOverrideError:
            return self._empty_state()

    def check_override(self, compose_dir):
        """Raise ForeignOverrideError if the project's override file is not
        Docker-Shell's own."""
        self._load_state(compose_dir)

    def adopt_foreign_override(self, compose_dir):
        """Set the user's own override file aside so Docker-Shell can write
        its own. "Reset project" puts it back. Returns the backup path."""
        ov_path = override_path_for(self._require_compose_file(compose_dir))
        backup = self.override_backup_path(compose_dir)
        if backup.exists():
            raise FileExistsError(str(backup))
        os.replace(str(ov_path), str(backup))
        log.info("Existing override set aside: %s -> %s", ov_path, backup)
        return backup

    def _state_from_meta(self, meta):
        state = self._empty_state()
        for host, dest in (meta.get("mounts") or {}).items():
            state["mounts"][str(host)] = _norm_dest(dest)
        for sname, raw in (meta.get("services") or {}).items():
            if not isinstance(raw, dict):
                continue
            svc = {"folders": {}}
            if raw.get("managed"):
                svc["managed"] = True
            if raw.get("network") in ("none", "default"):
                svc["network"] = str(raw["network"])
            if raw.get("ram"):
                svc["ram"] = str(raw["ram"])
            for dest, info in (raw.get("folders") or {}).items():
                if isinstance(info, dict) and info.get("mode") in MOUNT_MODE_IDS:
                    svc["folders"][_norm_dest(dest)] = {
                        "host": str(info["host"]) if info.get("host") else None,
                        "mode": str(info["mode"]),
                    }
            state["services"][str(sname)] = svc
        return state

    @staticmethod
    def _state_to_meta(state):
        meta = {"version": STATE_VERSION}
        if state["mounts"]:
            meta["mounts"] = dict(state["mounts"])
        services = {}
        for sname, svc in state["services"].items():
            out = {}
            if svc.get("managed"):
                out["managed"] = True
            if svc.get("network"):
                out["network"] = svc["network"]
            if svc.get("ram"):
                out["ram"] = svc["ram"]
            if svc.get("folders"):
                out["folders"] = {
                    dest: {"host": info.get("host"), "mode": info["mode"]}
                    for dest, info in svc["folders"].items()}
            if out:
                services[sname] = out
        if services:
            meta["services"] = services
        return meta

    def _migrate_legacy(self, compose_dir, data):
        """Read an override written by Docker-Shell <= 1.3 into the state
        model (base mounts, masks, 'main folder only', RAM limit)."""
        state = self._empty_state()
        meta = data.get(STATE_KEY) if isinstance(data.get(STATE_KEY), dict) else {}
        for host, dest in (meta.get("mounts") or {}).items():
            state["mounts"][str(host)] = _norm_dest(dest)

        for sname, conf in data["services"].items():
            sname = str(sname)
            known = [(host, dest) for host, dest in state["mounts"].items()]
            known += [(src, dest) for src, dest
                      in self._compose_volumes(compose_dir, sname)
                      if not is_mask_source(src)]
            svc = {"managed": True, "folders": {}}
            masks = []
            for vol in conf.get("volumes") or []:
                src, dest = self._vol_src_dest(vol)
                if not src or not dest:
                    continue
                dest = _norm_dest(dest)
                if is_mask_source(src):
                    masks.append(dest)
                else:
                    svc["folders"][dest] = {
                        "host": str(Path(os.path.expanduser(src))),
                        "mode": "ro" if self._vol_is_ro(vol) else "rw",
                    }
            for dest in masks:
                parent = svc["folders"].get(_norm_dest(dest.rsplit("/", 1)[0]))
                if parent and parent["mode"] in ("ro", "main_only"):
                    parent["mode"] = "main_only"   # sub-mask of that mode
                    continue
                svc["folders"][dest] = {
                    "host": self._host_for_dest(known, dest), "mode": "masked"}
            limits = (((conf.get("deploy") or {}).get("resources") or {})
                      .get("limits") or {})
            if limits.get("memory"):
                svc["ram"] = str(limits["memory"])
            state["services"][sname] = svc
        return state

    @staticmethod
    def _host_for_dest(known, dest):
        """Host folder behind a container path, given (host, dest) pairs
        (exact match or derived from the closest mounted parent)."""
        best = None
        for host, known_dest in known:
            known_dest = _norm_dest(known_dest)
            if known_dest == dest:
                return str(host)
            if _is_under(dest, known_dest):
                if best is None or len(known_dest) > len(best[0]):
                    rel = dest[len(known_dest.rstrip("/")) + 1:]
                    best = (known_dest, str(Path(host) / rel))
        return best[1] if best else None

    # ── Rendering the override from the state ──────────────────

    @staticmethod
    def _subfolders(host):
        """Names of the real first-level subdirectories (no symlinks)."""
        try:
            return sorted(e.name for e in Path(host).iterdir()
                          if e.is_dir() and not e.is_symlink())
        except OSError:
            return []

    def _render_volumes(self, folders, main_masks=()):
        """Volume entries for the managed folders of one service.

        Parents are handled before their subfolders. Nothing is mounted
        below a masked folder (it is hidden anyway, and Docker could not
        create the mount point inside the read-only sacrificial folder) —
        that includes folders the main compose file hides permanently
        (main_masks). A folder with its own setting wins over the
        generated sub-mask of a 'main folder only' parent."""
        entries = {}
        masked_roots = [d for d in main_masks if d not in folders]
        for dest in sorted(folders, key=lambda d: (d.count("/"), d)):
            if any(dest == root or _is_under(dest, root)
                   for root in masked_roots):
                continue
            info = folders[dest]
            host, mode = info.get("host"), info["mode"]
            if mode == "masked" or not host:
                entries[dest] = f"{TEMP_LEER}:{dest}:ro"
                masked_roots.append(dest)
            elif mode in ("ro", "main_only"):
                entries[dest] = f"{host}:{dest}:ro"
                if mode == "main_only":
                    for name in self._subfolders(host):
                        sub = f"{dest.rstrip('/')}/{name}"
                        entries.setdefault(sub, f"{TEMP_LEER}:{sub}:ro")
            else:
                entries[dest] = f"{host}:{dest}"
        return list(entries.values())

    def _render_override(self, compose_dir, state):
        """Complete override document for the state, or None if there is
        nothing to manage (the file is removed then)."""
        main_services = self._main_services(compose_dir)
        services = {}
        for sname, svc in state["services"].items():
            main_svc = main_services.get(sname, {})
            out = {}
            if svc.get("managed"):
                # Safety defaults — never on top of what the project sets
                if cfg("run_as_user", True) and "user" not in main_svc:
                    out["user"] = self.uid_gid
                if "logging" not in main_svc:
                    out["logging"] = _logging_default()

            network = svc.get("network")
            if network == "none":
                if main_svc.get("network_mode") != "none":
                    out["network_mode"] = "none"
                if "networks" in main_svc:
                    # network_mode and networks are mutually exclusive
                    out["networks"] = RESET
            elif network == "default" and main_svc.get("network_mode") == "none":
                out["network_mode"] = RESET

            main_masks = [dest for src, dest
                          in self._compose_volumes(compose_dir, sname)
                          if is_mask_source(src)]
            volumes = self._render_volumes(svc.get("folders") or {},
                                           main_masks)
            if volumes:
                out["volumes"] = volumes

            ram = svc.get("ram")
            if ram:
                has_mem_limit = "mem_limit" in main_svc
                has_deploy_limit = "memory" in (
                    ((main_svc.get("deploy") or {}).get("resources") or {})
                    .get("limits") or {})
                value = RESET if ram == "off" else ram
                if has_mem_limit:
                    # same key as the main file — a second, different limit
                    # under deploy would be rejected by Compose
                    out["mem_limit"] = value
                if has_deploy_limit or (ram != "off" and not has_mem_limit):
                    out["deploy"] = {"resources": {"limits": {"memory": value}}}
            if out:
                services[sname] = out

        meta = self._state_to_meta(state)
        if not services and len(meta) == 1:
            return None
        doc = {}
        if services:
            doc["services"] = services
        doc[STATE_KEY] = meta
        return doc

    def _validate_candidate(self, compose_dir, base, text):
        """Let Compose check main file + new override BEFORE the override
        on disk is replaced, so a rejected configuration never leaves the
        project unable to start."""
        fd, tmp = tempfile.mkstemp(dir=str(compose_dir),
                                   prefix=".docker_shell_candidate_",
                                   suffix=".yml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            _, err, rc = self._run(
                ["docker", "compose", "-f", str(base), "-f", tmp,
                 "config", "-q"],
                timeout=30, cwd=str(compose_dir))
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if rc > 0:
            raise ValueError(
                tr("Compose rejects this configuration:\n{}").format(err))

    def _save_state(self, compose_dir, state):
        """Render the state and write the override file (or remove it when
        nothing is managed any more)."""
        base = self._require_compose_file(compose_dir)
        ov_path = override_path_for(base)
        doc = self._render_override(compose_dir, state)
        if doc is None:
            if ov_path.exists():
                ov_path.unlink()
                log.info("Override removed (nothing managed): %s", ov_path)
            return
        text = OVERRIDE_HEADER + dump_compose_yaml(doc)
        self._validate_candidate(compose_dir, base, text)
        _write_atomic(ov_path, text)
        log.info("Override written: %s", ov_path)

    # ── Orphaned masks ─────────────────────────────────────────

    def find_orphaned_masks(self, compose_dir, service_name):
        """Mask entries in the override whose host origin no longer exists.

        Such entries make the container fail to start when Docker cannot
        create the mount point (e.g. sub-mask below a read-only parent
        mount whose host folder was deleted). Returns [(dest, host), ...].
        """
        state = self._read_state(compose_dir)
        folders = (state["services"].get(service_name) or {}).get("folders") or {}
        try:
            _, override = self._read_override(compose_dir)
        except (OSError, yaml.YAMLError):
            return []
        svc = (override.get("services") or {}).get(service_name) or {}
        if not isinstance(svc, dict):
            return []

        known = [(info.get("host"), dest) for dest, info in folders.items()
                 if info.get("host")]
        known += list(state["mounts"].items())
        known += list(self._main_mapping(compose_dir, service_name).items())
        known += [(src, dest) for src, dest
                  in self._compose_volumes(compose_dir, service_name)
                  if not is_mask_source(src)]

        orphans = []
        for vol in svc.get("volumes") or []:
            src, dest = self._vol_src_dest(vol)
            if not is_mask_source(src):
                continue
            dest = _norm_dest(dest)
            host = self._host_for_dest(known, dest)
            if host and not Path(host).exists():
                orphans.append((dest, host))
        return orphans

    def remove_orphaned_masks(self, compose_dir, service_name):
        """Drop orphaned masks. Returns the number of removed entries (the
        caller applies afterwards)."""
        orphans = self.find_orphaned_masks(compose_dir, service_name)
        if not orphans:
            return 0
        state = self._load_state(compose_dir)
        folders = (state["services"].get(service_name) or {}).get("folders") or {}
        for dest, _ in orphans:
            folders.pop(dest, None)   # folders hidden on their own
        # sub-masks of 'main folder only' are regenerated from the folder
        # as it is now, so the deleted ones simply disappear
        self._save_state(compose_dir, state)
        log.info("Removed %d orphaned mask(s)", len(orphans))
        return len(orphans)

    # ── Container scan ─────────────────────────────────────────

    def scan_containers(self, target_folder=None):
        """Find running containers.

        Returns list of dicts:
            {id, name, service_name, compose_dir | None, warning, new_mount}
        """
        out, err, rc = self._run(["docker", "ps", "--format", "{{.ID}}"])
        if rc != 0:
            log.error("docker ps failed: %s", err)
            return []

        target = Path(target_folder).resolve() if target_folder else None
        containers = []
        for cid in out.splitlines():
            cid = cid.strip()
            if not cid:
                continue

            out, _, rc = self._run(["docker", "inspect", cid])
            if rc != 0:
                continue

            try:
                data = json.loads(out)[0]
            except (ValueError, IndexError, TypeError):
                continue

            name = (data.get("Name") or "").lstrip("/")
            labels = (data.get("Config") or {}).get("Labels") or {}
            compose_dir = labels.get("com.docker.compose.project.working_dir")
            service_name = labels.get("com.docker.compose.service", name)

            if not compose_dir:
                containers.append({
                    "id": cid,
                    "name": name,
                    "service_name": None,
                    "compose_dir": None,
                    "warning": True,
                })
            else:
                # List every compose container and mark whether the target
                # folder is already known there: a live bind mount, the
                # main compose file, or the folders managed by Docker-Shell
                # (live mounts alone are not enough: while masked, the
                # mount source is the sacrificial folder). Unknown folders
                # can be added on apply (new_mount=True).
                is_known = target is not None and (
                    self._live_dest(data.get("Mounts"), target) is not None
                    or self.resolve_dest_any(compose_dir, service_name,
                                             target, quick=True) is not None)
                containers.append({
                    "id": cid,
                    "name": name,
                    "service_name": service_name,
                    "compose_dir": compose_dir,
                    "warning": False,
                    "new_mount": target is not None and not is_known,
                })

        return containers

    # ── Status ─────────────────────────────────────────────────

    def get_status(self, container_id, target_folder, compose_dir=None,
                   service_name=None):
        """Current state of the folder inside the container.

        Returns dict (None if the container cannot be inspected):
            is_isolated       network_mode is "none"
            memory_bytes/_gb  RAM limit (0 = none; _gb rounded, min. 1)
            mounts            live mount entries that concern the folder
            mount_mode        "rw" | "ro" | "masked" | "main_only" | None
                              (None = not mounted)
            inherited         no own mount, covered by a parent mount
            has_parent_mount  a mount above the folder exists
            hidden_subfolders number of masked folders below it
            dest              container path of the folder
            live_dest         set if `dest` is only known from the running
                              container (not from compose file or state)
        """
        out, _, rc = self._run(["docker", "inspect", container_id])
        if rc != 0:
            return None
        try:
            data = json.loads(out)[0]
        except (ValueError, IndexError, TypeError):
            return None

        hc = data.get("HostConfig") or {}
        mounts = data.get("Mounts") or []

        is_isolated = hc.get("NetworkMode", "default") == "none"
        mem_bytes = hc.get("Memory") or 0
        memory_gb = max(1, round(mem_bytes / GIB)) if mem_bytes > 0 else 0

        # Stable container path: main compose file, then Docker-Shell's own
        # state. The live mount source is useless as a key while the folder
        # is masked (it is the sacrificial folder then) and only serves as
        # a last resort.
        real_target = Path(str(target_folder)).resolve()
        target_dest = live_dest = state_mode = None
        explicit_masks = set()
        if compose_dir and service_name:
            state = self._read_state(compose_dir)
            target_dest = (
                self.resolve_container_dest(compose_dir, service_name,
                                            real_target)
                or self._state_dest(state, service_name, real_target))
            if not target_dest:
                live_dest = self._live_dest(mounts, real_target)
                # Genuinely new folder: the dest it WOULD get on apply
                target_dest = live_dest or default_new_dest(target_folder)
            target_dest = _norm_dest(target_dest)
            folders = (state["services"].get(service_name) or {}).get("folders") or {}
            if target_dest in folders:
                state_mode = folders[target_dest]["mode"]
            explicit_masks = {d for d, info in folders.items()
                              if info["mode"] == "masked"}
            explicit_masks |= set(
                self._main_mapping(compose_dir, service_name).values())
        else:
            target_dest = self._live_dest(mounts, real_target)

        base = parent = None
        sub_masks = []
        for m in mounts:
            if not target_dest:
                break
            source = m.get("Source") or ""
            dest = _norm_dest(m.get("Destination"))
            read_only = (m.get("RW") is False
                         or "ro" in str(m.get("Mode") or "").split(","))
            entry = {
                "source": source,
                "dest": dest,
                "mode": "ro" if read_only else "rw",
                "masked": is_mask_source(source),
                "inherited": False,
            }
            if dest == target_dest:
                base = entry
            elif entry["masked"] and _is_under(dest, target_dest):
                sub_masks.append(entry)     # hidden folder below the target
            elif _is_under(target_dest, dest):
                # A mount above the target covers it — rights are inherited
                # from the deepest such parent
                if parent is None or len(dest) > len(parent["dest"]):
                    parent = dict(entry, inherited=True)

        inherited = False
        if base:
            if base["masked"]:
                mode = "masked"
            elif base["mode"] == "ro":
                # 'Main folder only' = read-only base + generated sub-masks.
                # Folders that were hidden on their own do not count.
                generated = [s for s in sub_masks
                             if s["dest"] not in explicit_masks
                             and _norm_dest(s["dest"].rsplit("/", 1)[0]) == target_dest]
                if state_mode == "main_only" or (state_mode is None and generated):
                    mode = "main_only"
                else:
                    mode = "ro"
            else:
                mode = "rw"
            mount_entries = [base] + sub_masks
        elif parent:
            inherited = True
            mode = "masked" if parent["masked"] else parent["mode"]
            mount_entries = [parent] + sub_masks
        else:
            mode = None
            mount_entries = []

        return {
            "is_isolated": is_isolated,
            "memory_gb": memory_gb,
            "memory_bytes": mem_bytes,
            "mounts": mount_entries,
            "mount_mode": mode,
            "inherited": inherited,
            "has_parent_mount": parent is not None,
            "hidden_subfolders": len(sub_masks) if mode in ("rw", "ro") else 0,
            "dest": target_dest,
            "live_dest": live_dest,
        }

    # ── Changing the configuration ─────────────────────────────

    @staticmethod
    def _ram_value(config):
        """RAM setting of a config dict as state value: compose memory
        string, or "off" for no limit."""
        exact = config.get("ram_limit_bytes")
        if exact and exact > 0:
            return format_memory(int(exact))
        gb = config.get("ram_limit_gb") or 0
        return f"{int(gb)}G" if gb > 0 else "off"

    def _target_dest(self, compose_dir, service_name, state, target, config):
        """Container path for the target folder of an action."""
        dest = _norm_dest(
            self.resolve_container_dest(compose_dir, service_name, target)
            or self._state_dest(state, service_name, target)
            or config.get("new_dest")
            or default_new_dest(target))
        # A volume entry reads "host:container[:mode]". A colon inside one
        # of the paths would be taken for a separator and a relative
        # container path for something else — Compose accepts both without
        # complaint, so refuse here instead of mounting the wrong thing.
        for path in (str(target), dest):
            if ":" in path or not path.startswith("/"):
                raise ValueError(tr(
                    "This path cannot be used for a mount (it must be "
                    "absolute and must not contain ':'):\n{}").format(path))
        return dest

    def _set_network_state(self, compose_dir, state, enable_network,
                           service_name):
        """Record network isolation in the state. With network_scope=service
        in the config only service_name is touched, otherwise every service
        of the project."""
        names = list(self._main_services(compose_dir))
        if cfg("network_scope", "all") == "service" and service_name:
            names = [service_name]
        elif service_name and service_name not in names:
            names.append(service_name)

        if not enable_network:
            for name in names:
                state["services"].setdefault(name, {"folders": {}})["network"] = "none"
            return

        # Docker-Shell <= 1.3 wrote the isolation into the main compose file
        self._undo_legacy_network(compose_dir, names)
        for name in names:
            if name in state["services"]:
                state["services"][name].pop("network", None)
        # The selected service is isolated by the project itself: lifting
        # that is an explicit wish for this one service only — other
        # services keep whatever their compose file says.
        if service_name and self._main_services(compose_dir).get(
                service_name, {}).get("network_mode") == "none":
            state["services"].setdefault(
                service_name, {"folders": {}})["network"] = "default"

    def set_network(self, compose_dir, enable_network, service_name=None):
        """Network isolation on/off.

        enable_network=False -> network_mode: "none" via the override
        enable_network=True  -> isolation lifted again
        The main compose file is not edited: the project's own network
        settings (network_mode, networks) come back unchanged when the
        isolation is lifted.
        """
        self._require_compose_file(compose_dir)
        state = self._load_state(compose_dir)
        self._set_network_state(compose_dir, state, enable_network, service_name)
        self._save_state(compose_dir, state)

    def write_override(self, compose_dir, service_name, config):
        """Apply a folder configuration and regenerate the override file.

        config dict contains:
            target_folder    (str)  — target folder on the host
            mount_mode       (str)  — "rw" | "ro" | "masked" | "main_only"
            ram_limit_gb     (int)  — 0 = no limit
            ram_limit_bytes  (int)  — optional exact limit (wins over _gb)
            enable_network   (bool) — optional: also switch the isolation
            new_dest         (str)  — optional container path for a folder
                                      that is not mounted yet
            reset_subtree    (bool) — optional: forget the individual
                                      settings of all subfolders ("Unmask")

        Only the target folder is changed; all other folders and services
        Docker-Shell manages in this project keep their settings.
        """
        self._require_compose_file(compose_dir)
        target = Path(str(config["target_folder"])).resolve()
        mode = config.get("mount_mode", "rw")
        if mode not in MOUNT_MODE_IDS:
            mode = "rw"

        state = self._load_state(compose_dir)
        main_dest = self.resolve_container_dest(compose_dir, service_name, target)
        target_dest = self._target_dest(compose_dir, service_name, state,
                                        target, config)

        svc = state["services"].setdefault(service_name, {"folders": {}})
        svc["managed"] = True
        folders = svc.setdefault("folders", {})
        if config.get("reset_subtree"):
            for dest in [d for d in folders if _is_under(d, target_dest)]:
                del folders[dest]
        folders[target_dest] = {"host": str(target), "mode": mode}
        if not main_dest:
            # Not in the main compose file -> remember the container path so
            # the folder stays resolvable even while it is masked
            state["mounts"][str(target)] = target_dest
        svc["ram"] = self._ram_value(config)

        if "enable_network" in config:
            self._set_network_state(compose_dir, state,
                                    bool(config["enable_network"]), service_name)
        self._save_state(compose_dir, state)

    # ── Apply ──────────────────────────────────────────────────

    def apply_compose(self, compose_dir):
        """Run docker compose up -d in the project directory.

        Returns (success: bool, error_message: str | None)
        """
        _, err, rc = self._run(
            ["docker", "compose", "up", "-d"],
            timeout=120,
            cwd=str(compose_dir),
        )
        if rc == 0:
            return True, None
        return False, tr("docker compose up failed (rc={}):\n{}").format(rc, err)

    # ── Persist / remove share (main compose) ──────────────────

    def _target_entries(self, target_folder, target_dest, mount_mode):
        """Volume strings for the target folder in the given mount mode
        (base entry + sub-masks for 'main folder only')."""
        if mount_mode == "masked":
            return [f"{TEMP_LEER}:{target_dest}:ro"]
        if mount_mode not in ("ro", "main_only"):
            return [f"{target_folder}:{target_dest}"]
        entries = [f"{target_folder}:{target_dest}:ro"]
        if mount_mode == "main_only":
            for name in self._subfolders(target_folder):
                entries.append(
                    f"{TEMP_LEER}:{target_dest.rstrip('/')}/{name}:ro")
        return entries

    def _is_target_related(self, vol, target_dest, keep=()):
        """Does this volume entry belong to the target folder: its base
        mount or one of its sub-masks? Masks listed in `keep` (folders that
        were hidden on their own) are not touched."""
        src, dest = self._vol_src_dest(vol)
        dest = _norm_dest(dest)
        if dest == target_dest:
            return True
        return (is_mask_source(os.path.expanduser(src))
                and _is_under(dest, target_dest) and dest not in keep)

    def _load_main_compose(self, compose_dir):
        """(path, parsed dict) of the main compose file for editing. Keeps a
        copy of the file from before Docker-Shell first rewrote it."""
        path = self._require_compose_file(compose_dir)
        backup = self._backup_path(compose_dir)
        if not backup.exists():
            shutil.copy2(path, backup)
            log.info("Backup created: %s", backup)
        return path, load_compose_yaml(path)

    def _write_main_compose(self, path, compose):
        _write_atomic(path, dump_compose_yaml(compose))
        self._volume_cache.pop(str(path), None)

    @staticmethod
    def _child_dict(parent, key):
        """parent[key] as a dict, created if missing or empty."""
        if not isinstance(parent.get(key), dict):
            parent[key] = {}
        return parent[key]

    def persist_to_main(self, compose_dir, service_name, config):
        """Write the target folder's mount config (and RAM limit) into the
        MAIN compose file, so it survives override deletion and a reset.

        A permanently hidden folder is replaced by the sacrificial folder
        in the volumes list; its real path is remembered under
        ``x-docker-shell`` so the folder can be shown again later."""
        target = Path(str(config["target_folder"])).resolve()
        mount_mode = config.get("mount_mode", "rw")
        target_dest = self._target_dest(
            compose_dir, service_name, self._read_state(compose_dir),
            target, config)

        path, compose = self._load_main_compose(compose_dir)
        services = compose.get("services")
        svc = services.get(service_name) if isinstance(services, dict) else None
        if not isinstance(svc, dict):
            raise ValueError(
                tr("Service '{}' not found in the compose file.").format(service_name))

        meta = self._child_dict(compose, STATE_KEY)
        hidden = self._child_dict(self._child_dict(meta, "masked"), service_name)
        hidden.pop(str(target), None)
        keep = {_norm_dest(d) for d in hidden.values()}

        kept = [v for v in (svc.get("volumes") or [])
                if not self._is_target_related(v, target_dest, keep)]
        svc["volumes"] = kept + self._target_entries(
            str(target), target_dest, mount_mode)
        if mount_mode == "masked":
            hidden[str(target)] = target_dest
        if not hidden:
            del meta["masked"][service_name]
        if not meta["masked"]:
            del meta["masked"]
        if not meta:
            del compose[STATE_KEY]

        ram = self._ram_value(config)
        limits = ((svc.get("deploy") or {}).get("resources") or {}).get("limits")
        if ram == "off":
            svc.pop("mem_limit", None)
            if isinstance(limits, dict):
                limits.pop("memory", None)
        elif "mem_limit" in svc:
            svc["mem_limit"] = ram
            if isinstance(limits, dict) and "memory" in limits:
                limits["memory"] = ram
        else:
            deploy = self._child_dict(svc, "deploy")
            resources = self._child_dict(deploy, "resources")
            self._child_dict(resources, "limits")["memory"] = ram

        self._write_main_compose(path, compose)
        log.info("Persisted to main compose: %s (%s -> %s)",
                 path, target, mount_mode)

    def parent_mount_of(self, compose_dir, service_name, target_folder):
        """Container path of a configured mount above the target folder
        (main compose file or Docker-Shell state), or None."""
        target = Path(str(target_folder)).resolve()
        state = self._read_state(compose_dir)
        target_dest = self._target_dest(compose_dir, service_name, state,
                                        target, {})
        dests = [dest for _, dest in
                 self._compose_volumes(compose_dir, service_name)]
        dests += list((state["services"].get(service_name) or {})
                      .get("folders") or {})
        parents = [d for d in dests if _is_under(target_dest, d)]
        return max(parents, key=len) if parents else None

    def remove_share(self, compose_dir, service_name, target_folder):
        """Remove the target folder's mount (and everything Docker-Shell set
        up below it) from BOTH the main compose file and the override, then
        apply.

        A folder that is only reachable through the mount of a parent
        folder has no share of its own — removing "it" would not take any
        access away, so that is refused (ValueError).

        Returns (success: bool, error_message: str | None)
        """
        target = Path(str(target_folder)).resolve()
        state = self._load_state(compose_dir)
        target_dest = self._target_dest(compose_dir, service_name, state,
                                        target, {})
        parent = self.parent_mount_of(compose_dir, service_name, target)
        if parent:
            raise ValueError(tr(
                "This folder is part of the mount of its parent folder "
                "({}), so it has no share of its own to remove.\n\nUse "
                "\"Hidden (masked)\" to hide it, or remove the share of the "
                "parent folder.").format(parent))

        def concerns_target(dest):
            return dest == target_dest or _is_under(dest, target_dest)

        def is_share_of_target(vol):
            """The folder's own mount, masks below it, and mounts of its
            subfolders."""
            if self._is_target_related(vol, target_dest):
                return True
            src, dest = self._vol_src_dest(vol)
            if not src or not _is_under(_norm_dest(dest), target_dest):
                return False
            try:
                src_path = Path(os.path.expanduser(src)).resolve()
            except OSError:
                return False
            return src_path == target or target in src_path.parents

        # Main compose
        path, compose = self._load_main_compose(compose_dir)
        services = compose.get("services")
        svc = services.get(service_name) if isinstance(services, dict) else None
        changed = False
        if isinstance(svc, dict) and svc.get("volumes"):
            kept = [v for v in svc["volumes"] if not is_share_of_target(v)]
            if len(kept) != len(svc["volumes"]):
                svc["volumes"] = kept
                changed = True
        meta = compose.get(STATE_KEY)
        masked = meta.get("masked") if isinstance(meta, dict) else None
        hidden = masked.get(service_name) if isinstance(masked, dict) else None
        if isinstance(hidden, dict):
            for host in [h for h, d in hidden.items()
                         if concerns_target(_norm_dest(d))]:
                del hidden[host]
                changed = True
            if not hidden:
                del masked[service_name]
            if not masked:
                del meta["masked"]
            if not meta:
                del compose[STATE_KEY]
        if changed:
            self._write_main_compose(path, compose)
            log.info("Share removed from main compose: %s", target_dest)

        # Docker-Shell state (override)
        svc_state = state["services"].get(service_name)
        if svc_state:
            for dest in [d for d in svc_state.get("folders") or {}
                         if concerns_target(d)]:
                del svc_state["folders"][dest]
        for host in [h for h, d in state["mounts"].items()
                     if concerns_target(d)
                     and (Path(h) == target or target in Path(h).parents)]:
            del state["mounts"][host]
        self._save_state(compose_dir, state)

        return self.apply_compose(compose_dir)

    # ── Reset ──────────────────────────────────────────────────

    @staticmethod
    def _strip_legacy_network(main, original, scope=None):
        """Take `network_mode: none` out of `main` wherever `original` (the
        backup) did not have it. Returns True if something changed."""
        main_services = main.get("services") if isinstance(main, dict) else None
        orig_services = (original.get("services")
                         if isinstance(original, dict) else None)
        if not isinstance(main_services, dict) or not isinstance(orig_services, dict):
            return False
        changed = False
        for name, conf in main_services.items():
            orig = orig_services.get(name)
            if scope is not None and name not in scope:
                continue
            if not isinstance(conf, dict) or not isinstance(orig, dict):
                continue
            if conf.get("network_mode") == "none" \
                    and orig.get("network_mode") != "none":
                if "network_mode" in orig:
                    conf["network_mode"] = orig["network_mode"]
                else:
                    del conf["network_mode"]
                changed = True
        return changed

    def _undo_legacy_network(self, compose_dir, scope=None):
        """Docker-Shell <= 1.3 switched the network off by writing
        `network_mode: none` into the main compose file (after backing the
        original up). Take those entries out again; entries the original
        already had are the user's and stay.

        If that was the only thing the old version changed, the untouched
        original is put back instead (comments, layout and exact values
        included) and the backup has done its job."""
        path = find_compose_file(compose_dir)
        backup = self._backup_path(compose_dir)
        if not path or not backup.exists():
            return False
        try:
            main = load_compose_yaml(path)
            original = load_compose_yaml(backup)
        except (OSError, yaml.YAMLError) as e:
            log.warning("Cannot compare %s with its backup: %s", path, e)
            return False
        if not self._strip_legacy_network(main, original, scope):
            return False

        restore_original = False
        try:
            # Compare the way the old version saw both files (stock PyYAML)
            with open(path, encoding="utf-8") as f:
                old_main = yaml.safe_load(f)
            with open(backup, encoding="utf-8") as f:
                old_original = yaml.safe_load(f)
            self._strip_legacy_network(old_main, old_original, scope)
            restore_original = old_main == old_original
        except (OSError, yaml.YAMLError):
            pass

        if restore_original:
            shutil.copy2(backup, path)
            backup.unlink()
            log.info("Main compose restored from its backup: %s", path)
        else:
            _write_atomic(path, dump_compose_yaml(main))
            log.info("Legacy network isolation removed from %s", path)
        self._volume_cache.pop(str(path), None)
        return True

    def reset_compose(self, compose_dir):
        """Reset: remove Docker-Shell's override file (and with it every
        non-permanent setting), give back an override file of the user that
        was set aside, and undo network isolation written into the main
        compose file by Docker-Shell <= 1.3.

        Changes made with "Make permanent" / "Remove share" are part of the
        main compose file and stay.

        Returns (success: bool, error_message: str | None)
        """
        try:
            base = find_compose_file(compose_dir)
            if base:
                override = override_path_for(base)
                if override.exists():
                    try:
                        kind = self._classify_override(load_compose_yaml(override))
                    except (OSError, yaml.YAMLError):
                        kind = "foreign"
                    if kind != "foreign":
                        override.unlink()
                        log.info("Override deleted: %s", override)
                own = self.override_backup_path(compose_dir)
                if own.exists() and not override.exists():
                    os.replace(str(own), str(override))
                    log.info("Original override restored: %s", override)
                self._undo_legacy_network(compose_dir)

            return self.apply_compose(compose_dir)

        except Exception as e:
            return False, tr("Reset failed: {}").format(e)


# ════════════════════════════════════════════════════════════════
#  Environment preflight
# ════════════════════════════════════════════════════════════════

def preflight():
    """Check docker/compose availability. Returns an error string or None."""
    if shutil.which("docker") is None:
        return tr("Docker is not installed or not in PATH.")

    r = subprocess.run(["docker", "ps", "-q"], capture_output=True, text=True)
    if r.returncode != 0:
        return (tr("Cannot talk to the Docker daemon. Is it running and are "
                   "you in the 'docker' group?")
                + "\n\n" + r.stderr.strip())

    r = subprocess.run(["docker", "compose", "version"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return tr("Docker Compose v2 ('docker compose') is required but was "
                  "not found.")
    return None


# ════════════════════════════════════════════════════════════════
#  GUI — CustomTkinter app with panel switching
# ════════════════════════════════════════════════════════════════

class Tooltip:
    """Small hover tooltip (shown after a short delay below the widget)."""

    DELAY_MS = 550

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        self.after_id = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self.after_id = self.widget.after(self.DELAY_MS, self._show)

    def _show(self):
        if self.tip is not None:
            return
        import tkinter as _tk
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip = _tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        _tk.Label(
            self.tip, text=self.text, justify="left",
            background="#1c1c1c", foreground="#dddddd",
            relief="solid", borderwidth=1,
            font=("TkDefaultFont", 9), padx=8, pady=5, wraplength=340,
        ).pack()

    def _cancel(self):
        if self.after_id is not None:
            self.widget.after_cancel(self.after_id)
            self.after_id = None

    def _hide(self, _event=None):
        self._cancel()
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


# Canonical mount modes: (English label used as translation key, internal id)
MOUNT_MODES = [
    ("Read-Write", "rw"),
    ("Read-Only", "ro"),
    ("Hidden (masked)", "masked"),
    ("Main folder only", "main_only"),
]
MODE_LABELS = {mode: label for label, mode in MOUNT_MODES}


class DockerShellApp(ctk.CTk):
    """Main app: one window, two panels (container selection / config)."""

    # ── Init ───────────────────────────────────────────────────

    def __init__(self, target_folder):
        self.target_folder = Path(target_folder).resolve()
        self.backend = DockerBackend()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        # UI scale (auto = leave CustomTkinter's DPI detection alone)
        scale_map = {"small": 0.85, "medium": 1.0, "large": 1.25}
        scale = scale_map.get(str(cfg("ui_scale", "auto")))
        if scale:
            ctk.set_widget_scaling(scale)
            ctk.set_window_scaling(scale)

        super().__init__()
        self.title(APP_TITLE)
        win_w, win_h = 540, 540
        if cfg("window_position", "pointer") == "center":
            pos_x = max(0, (self.winfo_screenwidth() - win_w) // 2)
            pos_y = max(0, (self.winfo_screenheight() - win_h) // 2)
        else:
            # At the mouse position (slightly offset so the cursor lands
            # inside), clamped to the screen edges
            pos_x = max(0, min(self.winfo_pointerx() - 40,
                               self.winfo_screenwidth() - win_w - 10))
            pos_y = max(0, min(self.winfo_pointery() - 30,
                               self.winfo_screenheight() - win_h - 60))
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.resizable(False, False)
        self.bind("<Escape>", lambda e: self.quit())

        # State
        self.selected_container = None     # dict from scan_containers()
        self.current_status = None         # dict from get_status()
        self._ram_gb = 1                   # value of the RAM stepper
        self._ram_exact = None             # exact limit in bytes, if not whole GB

        self.main_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.main_frame.pack(fill="both", expand=True, padx=14, pady=12)

        self.panel_selection = ctk.CTkFrame(self.main_frame, fg_color="transparent")
        self.panel_config = ctk.CTkFrame(self.main_frame, fg_color="transparent")

        self._build_selection_panel()
        self._build_config_panel()

        self.show_selection()

    # ── Panel switching ────────────────────────────────────────

    def show_selection(self):
        """Show panel 1 (container selection)."""
        self.panel_config.pack_forget()
        self.panel_selection.pack(fill="both", expand=True)
        self._refresh_container_list()

    def show_config(self, container):
        """Show panel 2 (configuration)."""
        self.selected_container = container
        self.panel_selection.pack_forget()
        self.panel_config.pack(fill="both", expand=True)
        self._load_status(container)
        self.after(150, lambda: self._check_orphaned_masks(container))

    def _check_orphaned_masks(self, container):
        """Warn about masks whose host folders were deleted — they would
        make the container fail to start on its next recreate/reboot."""
        compose_dir = container.get("compose_dir")
        service_name = container.get("service_name")
        if not compose_dir or not service_name:
            return
        try:
            orphans = self.backend.find_orphaned_masks(compose_dir, service_name)
        except Exception:
            log.exception("Orphan check failed")
            return
        if not orphans:
            return
        listing = "\n".join(f"• {host}" for _, host in orphans)
        if not messagebox.askyesno(
                tr("Orphaned masks"),
                tr("This project has masks whose host folders no longer "
                   "exist:\n\n{}\n\nRemove these mask entries now? Otherwise "
                   "the container may fail to start after the next restart."
                   ).format(listing),
                parent=self):
            return
        try:
            self.backend.remove_orphaned_masks(compose_dir, service_name)
            success, err = self.backend.apply_compose(compose_dir)
            if not success:
                messagebox.showerror(tr("Error"), err, parent=self)
                return
            self._reload_after_apply(container, compose_dir)
        except Exception as e:
            log.exception("Orphan removal failed")
            messagebox.showerror(tr("Error"), str(e), parent=self)

    # ── Panel 1 — container selection ──────────────────────────

    def _menu_button(self, parent):
        """Small ⋯ button opening the app menu."""
        btn = ctk.CTkButton(
            parent, text="⋯", width=34, height=28,
            font=ctk.CTkFont(size=16, weight="bold"),
            fg_color="#333333", hover_color="#444444",
            command=self._open_menu,
        )
        Tooltip(btn, tr("Settings and project reset."))
        return btn

    def _open_menu(self):
        """App menu: settings + project reset."""
        import tkinter as _tk
        menu = _tk.Menu(self, tearoff=0)
        menu.add_command(label=tr("Settings…"), command=self._open_settings)
        menu.add_command(
            label=tr("Reset project…"), command=self._on_reset_project,
            state="normal" if self.selected_container else "disabled",
        )
        menu.add_separator()
        menu.add_command(label=f"Docker-Shell v{__version__}", state="disabled")
        menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def _build_selection_panel(self):
        p = self.panel_selection

        header = ctk.CTkFrame(p, fg_color="transparent")
        header.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(header, text=APP_TITLE,
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")
        self._menu_button(header).pack(side="right")
        ctk.CTkLabel(p, text=str(self.target_folder), font=ctk.CTkFont(size=12)).pack(anchor="w")

        ctk.CTkFrame(p, height=2, fg_color="#555555").pack(fill="x", pady=(8, 6))

        self.scroll_frame = ctk.CTkScrollableFrame(p)
        self.scroll_frame.pack(fill="both", expand=True)

    def _refresh_container_list(self):
        """Refresh the container list (called on panel show)."""
        for w in self.scroll_frame.winfo_children():
            w.destroy()

        containers = self.backend.scan_containers(str(self.target_folder))

        if not containers:
            ctk.CTkLabel(
                self.scroll_frame, text=tr("No running containers found."),
                font=ctk.CTkFont(size=14), text_color="#aaaaaa",
            ).pack(expand=True)
            return

        for ctr in containers:
            btn = ctk.CTkButton(
                self.scroll_frame,
                text=f"  {ctr['name']}",
                font=ctk.CTkFont(size=13),
                height=40,
                corner_radius=6,
                command=lambda c=ctr: self.on_container_selected(c),
            )
            btn.pack(fill="x", padx=4, pady=2)

            if ctr.get("warning"):
                # No compose project -> grayed out + warning
                btn.configure(state="disabled", fg_color="#333333", text_color="#888888")
                ctk.CTkLabel(
                    self.scroll_frame,
                    text=f"    ⚠ {tr('No compose project found')} ({ctr['name']})",
                    font=ctk.CTkFont(size=10),
                    text_color="#888888",
                ).pack(anchor="w", padx=(24, 0))

            elif ctr.get("compose_dir"):
                ctk.CTkLabel(
                    self.scroll_frame,
                    text=f"    📁 {ctr['compose_dir']}",
                    font=ctk.CTkFont(size=10),
                    text_color="#888888",
                ).pack(anchor="w", padx=(24, 0))
                if ctr.get("new_mount"):
                    ctk.CTkLabel(
                        self.scroll_frame,
                        text="    ➕ " + tr("Folder not mounted here yet — "
                                            "selecting will add it"),
                        font=ctk.CTkFont(size=10, weight="bold"),
                        text_color="#e6a23c",
                    ).pack(anchor="w", padx=(24, 0))

        ctk.CTkButton(
            self.scroll_frame, text=tr("Close"), fg_color="#333333",
            command=self.quit,
        ).pack(pady=(16, 0))

    def on_container_selected(self, container):
        """Container selected -> jump to the config panel."""
        if container.get("warning"):
            # Grayed-out containers are not selectable (F5)
            return
        self.show_config(container)

    def _find_container(self, service_name, compose_dir):
        """Re-resolve a container after compose up (new ID after recreate)."""
        for ctr in self.backend.scan_containers(str(self.target_folder)):
            if (not ctr.get("warning")
                    and ctr.get("service_name") == service_name
                    and ctr.get("compose_dir") == compose_dir):
                return ctr
        return None

    # ── Panel 2 — configuration ────────────────────────────────

    def _build_config_panel(self):
        p = self.panel_config

        header = ctk.CTkFrame(p, fg_color="transparent")
        header.pack(fill="x", pady=(0, 6))
        ctk.CTkButton(
            header, text="← " + tr("Back"), width=80, height=30, font=ctk.CTkFont(size=12),
            fg_color="#333333", command=self.show_selection,
        ).pack(side="left")
        self._menu_button(header).pack(side="right")

        self.lbl_container_title = ctk.CTkLabel(
            p, text="", font=ctk.CTkFont(size=16, weight="bold"),
        )
        self.lbl_container_title.pack(anchor="w")

        ctk.CTkFrame(p, height=2, fg_color="#555555").pack(fill="x", pady=(8, 4))

        # ── Status header (Q&A1) ────────────────────────────────
        self.lbl_status = ctk.CTkLabel(
            p, text="", font=ctk.CTkFont(size=12),
            wraplength=500, justify="left",
        )
        self.lbl_status.pack(anchor="w", pady=(0, 10))

        # ── Action buttons (pinned to the bottom, 2x2 grid) ──────
        frame_actions = ctk.CTkFrame(p, fg_color="transparent")
        frame_actions.pack(side="bottom", fill="x", pady=(14, 0))
        frame_actions.grid_columnconfigure((0, 1), weight=1, uniform="actions")

        self.btn_demask = ctk.CTkButton(
            frame_actions, text=tr("Unmask"), height=38,
            font=ctk.CTkFont(size=13),
            fg_color="#3a3a3a", hover_color="#4a4a4a",
            command=self._on_demask,
        )
        self.btn_demask.grid(row=0, column=0, sticky="ew", padx=(0, 5), pady=(0, 6))
        Tooltip(self.btn_demask, tr(
            "Lift all masks of this folder and set everything back to "
            "Read-Only."))

        self.btn_ok = ctk.CTkButton(
            frame_actions, text="OK", height=38,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#2b7a3e", hover_color="#349649",
            command=self._on_apply,
        )
        self.btn_ok.grid(row=0, column=1, sticky="ew", padx=(5, 0), pady=(0, 6))
        Tooltip(self.btn_ok, tr(
            "Apply the selected configuration (override file + project "
            "restart) and close."))

        self.btn_persist = ctk.CTkButton(
            frame_actions, text=tr("Make permanent"), height=32,
            font=ctk.CTkFont(size=12),
            fg_color="#3a3a3a", hover_color="#4a4a4a",
            command=self._on_persist,
        )
        self.btn_persist.grid(row=1, column=0, sticky="ew", padx=(0, 5))
        Tooltip(self.btn_persist, tr(
            "Also write this folder's configuration into the main compose "
            "file — survives override deletion and 'Reset project'."))

        self.btn_remove = ctk.CTkButton(
            frame_actions, text=tr("Remove share"), height=32,
            font=ctk.CTkFont(size=12),
            fg_color="#3a3a3a", hover_color="#5a3232",
            text_color="#e08080",
            command=self._on_remove,
        )
        self.btn_remove.grid(row=1, column=1, sticky="ew", padx=(5, 0))
        self.tip_remove = Tooltip(self.btn_remove, tr(
            "Remove this folder's mount from the main compose file and the "
            "override — the container loses access."))

        # Banner for not-yet-mounted folders (packed on demand, above card)
        self.banner_new_mount = ctk.CTkLabel(
            p, text="➕  " + tr("This folder is not mounted in the container "
                                "yet.\n\"OK\" adds it with the selected mount "
                                "mode."),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#f0b95a", fg_color="#42351c", corner_radius=8,
            wraplength=470, justify="center", pady=8,
        )

        # ── Options card ─────────────────────────────────────────
        card = ctk.CTkFrame(p, corner_radius=10)
        card.pack(fill="x")
        self.card = card

        def option_row(parent, label_key, first=False):
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=(14 if first else 10, 0))
            lbl = ctk.CTkLabel(row, text=tr(label_key), font=ctk.CTkFont(size=13))
            lbl.pack(side="left")
            return row, lbl

        def separator(parent):
            ctk.CTkFrame(parent, height=1, fg_color="#3d3d3d").pack(
                fill="x", padx=16, pady=(12, 0))

        # Web / network toggle
        row_net, lbl_net = option_row(card, "Web / Network", first=True)
        self.toggle_network = ctk.CTkSwitch(
            row_net, text="", width=50, command=self._on_network_toggle,
        )
        self.toggle_network.pack(side="right")
        tip_net = tr("On: the container has network/internet access. "
                     "Off: full isolation (network_mode: none).")
        Tooltip(lbl_net, tip_net)
        Tooltip(self.toggle_network, tip_net)
        separator(card)

        # RAM limit toggle + stepper (stepper right-aligned below the toggle)
        row_ram, lbl_ram = option_row(card, "Memory limit (RAM)")
        self.toggle_ram = ctk.CTkSwitch(
            row_ram, text="", width=50, command=self._on_ram_toggle,
        )
        self.toggle_ram.pack(side="right")
        tip_ram = tr("Limit the container's RAM. Off = no limit.")
        Tooltip(lbl_ram, tip_ram)
        Tooltip(self.toggle_ram, tip_ram)

        frame_stepper = ctk.CTkFrame(card, fg_color="transparent")
        frame_stepper.pack(fill="x", padx=16, pady=(8, 0))

        self.btn_ram_plus = ctk.CTkButton(
            frame_stepper, text="+", width=36, height=28, font=ctk.CTkFont(size=15),
            fg_color="#3a3a3a", hover_color="#4a4a4a",
            command=self._ram_increase, state="disabled",
        )
        self.btn_ram_plus.pack(side="right")

        self.lbl_ram_value = ctk.CTkLabel(
            frame_stepper, text="1 GB", font=ctk.CTkFont(size=14), width=64,
        )
        self.lbl_ram_value.pack(side="right")
        Tooltip(self.lbl_ram_value,
                tr("RAM limit in 1-GB steps (minimum 1 GB)."))

        self.btn_ram_minus = ctk.CTkButton(
            frame_stepper, text="−", width=36, height=28, font=ctk.CTkFont(size=15),
            fg_color="#3a3a3a", hover_color="#4a4a4a",
            command=self._ram_decrease, state="disabled",
        )
        self.btn_ram_minus.pack(side="right")
        separator(card)

        # Mount mode dropdown
        row_mount, lbl_mount = option_row(card, "Mount mode")
        self.dropdown_mount = ctk.CTkComboBox(
            row_mount,
            values=[tr(label) for label, _ in MOUNT_MODES],
            width=200, command=self._on_mount_change, state="readonly",
        )
        self.dropdown_mount.pack(side="right")
        tip_mount = tr("Read-Write: full access.\nRead-Only: no writes.\n"
                       "Hidden (masked): an empty read-only folder is "
                       "mounted over this one — data stays on disk but is "
                       "invisible in "
                       "the container.\nMain folder only: top level "
                       "read-only, every subfolder masked.")
        Tooltip(lbl_mount, tip_mount)
        Tooltip(self.dropdown_mount, tip_mount)

        # Bottom padding inside the card
        ctk.CTkFrame(card, height=14, fg_color="transparent").pack(fill="x")

    # ── Load status and fill the UI ────────────────────────────

    @staticmethod
    def _set_switch(switch, on):
        if on:
            switch.select()
        else:
            switch.deselect()

    def _set_actions_enabled(self, enabled):
        state = "normal" if enabled else "disabled"
        for btn in (self.btn_ok, self.btn_demask, self.btn_persist,
                    self.btn_remove):
            btn.configure(state=state)

    def _load_status(self, container):
        """Read status from docker inspect + update the UI."""
        cid = container["id"]
        cname = container["name"]
        self.lbl_container_title.configure(text=cname)

        status = self.backend.get_status(
            cid, self.target_folder,
            compose_dir=container.get("compose_dir"),
            service_name=container.get("service_name"),
        )
        if not status:
            # Nothing reliable on screen -> block the actions instead of
            # applying whatever a previously shown container left behind
            self.current_status = None
            self._set_actions_enabled(False)
            self.banner_new_mount.pack_forget()
            self.lbl_status.configure(
                text="⚠ " + tr("Status could not be read."),
                text_color="#ff6b6b",
            )
            return

        self.current_status = status
        self._set_actions_enabled(True)

        # Network status
        net_text = tr("Isolated") if status["is_isolated"] else tr("Web")
        self._set_switch(self.toggle_network, not status["is_isolated"])

        # RAM status — a limit that is not a whole number of GB (say 512 MB
        # from the compose file) is kept exactly until the stepper is used
        mem_bytes = status["memory_bytes"]
        has_ram = mem_bytes > 0
        self._set_switch(self.toggle_ram, has_ram)
        self._set_ram_stepper(
            status["memory_gb"] if has_ram else 1,
            exact_bytes=mem_bytes if has_ram and mem_bytes % GIB else None)
        self._on_ram_toggle()

        # Mount mode — decided by the folder's own mount (or the parent
        # mount it inherits from), never by masks further down
        mode = status["mount_mode"]
        if mode is None:
            mount_display = tr("Not mounted")
            # New folder: preselect the configured default mode (security
            # first -> read-only unless configured otherwise)
            default_mode = ("ro" if cfg("new_mount_default", "ro") == "ro"
                            else "rw")
            self.dropdown_mount.set(tr(MODE_LABELS[default_mode]))
            # Show the prominent banner above the options card
            self.banner_new_mount.pack(
                fill="x", pady=(0, 10), before=self.card)
        else:
            mount_display = tr(MODE_LABELS[mode])
            self.dropdown_mount.set(mount_display)
            notes = []
            if status["inherited"]:
                # Covered by a parent mount — rights are inherited
                notes.append(tr("inherited"))
            if status["hidden_subfolders"]:
                notes.append(tr("{} subfolder(s) hidden").format(
                    status["hidden_subfolders"]))
            if notes:
                mount_display += f" ({', '.join(notes)})"
            self.banner_new_mount.pack_forget()

        # A folder that is only reachable through its parent's mount has no
        # share of its own that could be removed
        self.btn_remove.configure(
            state="normal"
            if mode is not None and not status["has_parent_mount"]
            else "disabled")
        self.tip_remove.text = (
            tr("Not available: this folder is part of its parent folder's "
               "mount. Use \"Hidden (masked)\" to hide it.")
            if status["has_parent_mount"] else
            tr("Remove this folder's mount from the main compose file and "
               "the override — the container loses access."))

        ram_str = (self._format_bytes(mem_bytes) if has_ram
                   else tr("No limit"))
        status_line = (
            f"{tr('Network')}: {net_text} | {tr('RAM limit')}: {ram_str} | "
            f"{tr('Mount')}: {mount_display}"
        )
        self.lbl_status.configure(text=status_line, text_color="#aaaaaa")

    # ── RAM stepper logic ──────────────────────────────────────

    @staticmethod
    def _format_bytes(num_bytes):
        if num_bytes % GIB == 0:
            return f"{num_bytes // GIB} GB"
        if num_bytes >= GIB:
            return f"{num_bytes / GIB:.1f} GB"
        return f"{round(num_bytes / MIB)} MB"

    def _set_ram_stepper(self, gb, exact_bytes=None):
        """Set the RAM value and update the UI."""
        self._ram_gb = max(1, min(int(gb), 64))  # Q&A3: min 1 GB, cap 64
        self._ram_exact = exact_bytes
        self.lbl_ram_value.configure(
            text=(self._format_bytes(exact_bytes) if exact_bytes
                  else f"{self._ram_gb} GB"))

    def _on_ram_toggle(self):
        enabled = self.toggle_ram.get()
        state = "normal" if enabled else "disabled"
        self.btn_ram_minus.configure(state=state)
        self.btn_ram_plus.configure(state=state)

    def _ram_increase(self):
        if self._ram_exact:   # e.g. 1.5 GB -> 2 GB
            self._set_ram_stepper(self._ram_exact // GIB + 1)
        else:
            self._set_ram_stepper(self._ram_gb + 1)

    def _ram_decrease(self):
        if self._ram_exact:   # e.g. 1.5 GB -> 1 GB (minimum 1 GB)
            self._set_ram_stepper(max(1, self._ram_exact // GIB))
        elif self._ram_gb > 1:  # Q&A3: minimum 1 GB
            self._set_ram_stepper(self._ram_gb - 1)

    # ── Toggle callbacks (UI state only) ────────────────────────

    def _on_network_toggle(self):
        pass  # evaluated on apply

    def _on_mount_change(self, value):
        pass  # evaluated on apply

    def _selected_mount_mode(self):
        """Map the (translated) dropdown value back to the internal mode id."""
        shown = self.dropdown_mount.get()
        for label, mode in MOUNT_MODES:
            if tr(label) == shown:
                return mode
        return "rw"

    def _collect_config(self, mount_mode=None):
        """The settings shown in the panel as a backend config dict."""
        status = self.current_status or {}
        ram_on = bool(self.toggle_ram.get())
        config = {
            "target_folder": str(self.target_folder),
            "mount_mode": mount_mode or self._selected_mount_mode(),
            "ram_limit_gb": self._ram_gb if ram_on else 0,
            "ram_limit_bytes": self._ram_exact if ram_on else None,
        }
        # Network: only if the switch was actually flipped. Re-applying an
        # untouched switch would reach every service of the project (scope
        # "all") and undo isolation that was set for one of them on purpose.
        enable_network = bool(self.toggle_network.get())
        if enable_network == bool(status.get("is_isolated")):
            config["enable_network"] = enable_network
        # Mounted, but neither the compose file nor our own state says
        # where: keep the container path the folder has right now
        if status.get("live_dest"):
            config["new_dest"] = status["live_dest"]
        return config

    def _ask_new_dest_if_needed(self, config):
        """'Ask every time' mode: prompt for the container path when a brand
        new folder is being added. Returns False if the user cancelled."""
        is_new = (bool(self.current_status)
                  and self.current_status["mount_mode"] is None)
        if not is_new or cfg("add_new_mode", "host_path") != "ask":
            return True
        dialog = ctk.CTkInputDialog(
            text=tr("Container path for this folder:"), title=APP_TITLE)
        dest = (dialog.get_input() or "").strip()
        if not dest:
            return False  # cancelled -> abort the action
        if not dest.startswith("/"):
            dest = "/" + dest
        config["new_dest"] = dest
        return True

    def _run_guarded(self, compose_dir, action):
        """Run a backend action. If the project already has an override file
        of its own, ask before setting it aside. Returns the action's
        result, or None if the user declined."""
        try:
            return action()
        except ForeignOverrideError as e:
            if not messagebox.askyesno(
                    APP_TITLE,
                    tr("This project already has an override file that "
                       "Docker-Shell did not create:\n{}\n\nDocker-Shell "
                       "needs an override file of its own. Move yours to\n{}\n"
                       "and continue? Its settings stop applying until "
                       "\"Reset project\" puts it back.").format(
                        e.path, self.backend.override_backup_path(compose_dir)),
                    parent=self):
                return None
            self.backend.adopt_foreign_override(compose_dir)
            return action()

    # ── Action: OK (apply) ─────────────────────────────────────

    def _on_apply(self):
        """Apply the configuration -> write override + compose up."""
        container = self.selected_container
        if not container or not self.current_status:
            return

        compose_dir = container["compose_dir"]
        service_name = container.get("service_name", container["name"])

        config = self._collect_config()
        if not self._ask_new_dest_if_needed(config):
            return

        def action():
            # 1. Regenerate the override file (folder, RAM, network)
            self.backend.write_override(compose_dir, service_name, config)
            # 2. Run docker compose up -d
            return self.backend.apply_compose(compose_dir)

        try:
            result = self._run_guarded(compose_dir, action)
            if result is None:
                return
            success, err = result
            if not success:
                messagebox.showerror(tr("Error"), err, parent=self)
                return

            # Success -> close silently (Q&A3 F10)
            self.quit()

        except Exception as e:
            log.exception("Apply failed")
            messagebox.showerror(
                tr("Error"), tr("Apply failed:\n{}").format(e), parent=self)

    # ── Action: unmask ─────────────────────────────────────────

    def _on_demask(self):
        """Lift all masks -> everything back to read-only (Q&A3 F3)."""
        container = self.selected_container
        if not container or not self.current_status:
            return

        compose_dir = container["compose_dir"]
        service_name = container.get("service_name", container["name"])

        config = self._collect_config("ro")   # unmask -> everything RO
        config["reset_subtree"] = True        # incl. individually hidden subfolders

        def action():
            self.backend.write_override(compose_dir, service_name, config)
            return self.backend.apply_compose(compose_dir)

        try:
            result = self._run_guarded(compose_dir, action)
            if result is None:
                return
            success, err = result
            if not success:
                messagebox.showerror(tr("Error"), err, parent=self)
                return

            # compose up recreated the container, the old ID is stale ->
            # re-resolve and refresh the panel
            self._reload_after_apply(container, compose_dir)

        except Exception as e:
            log.exception("Unmask failed")
            messagebox.showerror(
                tr("Error"), tr("Unmask failed:\n{}").format(e), parent=self)

    # ── Action: make permanent ─────────────────────────────────

    def _on_persist(self):
        """Apply the current selection AND write it into the main compose
        file, so it survives override deletion / reset."""
        container = self.selected_container
        if not container or not self.current_status:
            return

        compose_dir = container["compose_dir"]
        service_name = container.get("service_name", container["name"])

        config = self._collect_config()
        if not self._ask_new_dest_if_needed(config):
            return

        def action():
            # Ask about a foreign override BEFORE the main file is touched
            self.backend.check_override(compose_dir)
            self.backend.persist_to_main(compose_dir, service_name, config)
            self.backend.write_override(compose_dir, service_name, config)
            return self.backend.apply_compose(compose_dir)

        try:
            result = self._run_guarded(compose_dir, action)
            if result is None:
                return
            success, err = result
            if not success:
                messagebox.showerror(tr("Error"), err, parent=self)
                return

            self._reload_after_apply(container, compose_dir)
            self.lbl_status.configure(
                text=self.lbl_status.cget("text") + "\n✔ "
                + tr("Saved to the main compose file — survives a reset now."),
            )

        except Exception as e:
            log.exception("Persist failed")
            messagebox.showerror(
                tr("Error"), tr("Make permanent failed:\n{}").format(e),
                parent=self)

    # ── Action: remove share ───────────────────────────────────

    def _on_remove(self):
        """Remove the folder's mount from main compose + override."""
        container = self.selected_container
        if not container or not self.current_status:
            return

        compose_dir = container["compose_dir"]
        service_name = container.get("service_name", container["name"])

        if not messagebox.askyesno(
                tr("Remove share"),
                tr("Remove the mount of\n{}\nfrom container '{}'?\n\n"
                   "The container will lose access to this folder.").format(
                    self.target_folder, container["name"]),
                parent=self):
            return

        try:
            result = self._run_guarded(
                compose_dir,
                lambda: self.backend.remove_share(
                    compose_dir, service_name, str(self.target_folder)))
            if result is None:
                return
            success, err = result
            if not success:
                messagebox.showerror(tr("Error"), err, parent=self)
                return

            self._reload_after_apply(container, compose_dir)

        except Exception as e:
            log.exception("Remove share failed")
            messagebox.showerror(
                tr("Error"), tr("Remove share failed:\n{}").format(e),
                parent=self)

    def _reload_after_apply(self, container, compose_dir):
        """Re-resolve the container after compose up and refresh the panel."""
        refreshed = self._find_container(
            container.get("service_name"), compose_dir)
        if refreshed:
            self.selected_container = refreshed
            self._load_status(refreshed)
        else:
            self.lbl_status.configure(
                text=tr("Applied — container is restarting, use 'Back' "
                        "to reload the status."),
                text_color="#aaaaaa",
            )

    # ── Action: reset project (menu) ───────────────────────────

    def _on_reset_project(self):
        """Remove Docker-Shell's override (non-permanent settings)."""
        container = self.selected_container
        if not container:
            return
        compose_dir = container["compose_dir"]

        if not messagebox.askyesno(
                tr("Reset project"),
                tr("Reset project '{}'?\n\nDocker-Shell's override file is "
                   "removed: every setting that was not made permanent is "
                   "reverted. Changes made with \"Make permanent\" or "
                   "\"Remove share\" are part of the main compose file and "
                   "stay.").format(compose_dir),
                parent=self):
            return

        try:
            success, err = self.backend.reset_compose(compose_dir)
            if not success:
                messagebox.showerror(tr("Error"), err, parent=self)
                return
            self._reload_after_apply(container, compose_dir)
        except Exception as e:
            log.exception("Reset failed")
            messagebox.showerror(
                tr("Error"), tr("Reset failed: {}").format(e), parent=self)

    # ── Settings dialog ────────────────────────────────────────

    def _open_settings(self):
        """Settings dialog writing to config.yml."""
        dlg = ctk.CTkToplevel(self)
        dlg.title(tr("Settings"))
        dlg.geometry(f"420x470+{self.winfo_x() + 60}+{self.winfo_y() + 60}")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()

        body = ctk.CTkFrame(dlg, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=12)

        def row(label_key, options, cfg_key, default, current=None):
            """Label + option menu bound to a config key. options maps
            config value -> display label."""
            frame = ctk.CTkFrame(body, fg_color="transparent")
            frame.pack(fill="x", pady=(0, 8))
            ctk.CTkLabel(frame, text=tr(label_key),
                         font=ctk.CTkFont(size=12)).pack(side="left")
            values = list(options.values())
            if current is None:
                current = str(cfg(cfg_key, default))
            var = ctk.StringVar(
                value=options.get(current, options[default]))
            ctk.CTkOptionMenu(frame, values=values, variable=var,
                              width=190, height=28,
                              font=ctk.CTkFont(size=12)).pack(side="right")
            return var, options

        pos_var, pos_opts = row(
            "Window position",
            {"pointer": tr("At mouse pointer"), "center": tr("Centered")},
            "window_position", "pointer")
        scale_var, scale_opts = row(
            "UI size",
            {"auto": tr("Auto"), "small": tr("Small"),
             "medium": tr("Medium"), "large": tr("Large")},
            "ui_scale", "auto")
        lang_opts = {"auto": tr("System language")}
        for code in available_languages():
            lang_opts[code] = code
        lang_var, _ = row("Language", lang_opts, "language", "auto")
        add_var, add_opts = row(
            "Adding new folders",
            {"host_path": tr("Use full host path"),
             "preset": tr("Use naming preset"),
             "ask": tr("Ask every time")},
            "add_new_mode", "host_path")
        newmode_var, newmode_opts = row(
            "Default mode for new folders",
            {"ro": tr("Read-Only"), "rw": tr("Read-Write")},
            "new_mount_default", "ro")
        net_var, net_opts = row(
            "Network toggle affects",
            {"all": tr("All services in the project"),
             "service": tr("Selected service only")},
            "network_scope", "all")
        user_var, user_opts = row(
            "Run container as your user",
            {"yes": tr("Yes"), "no": tr("No")},
            "run_as_user", "yes",
            current="yes" if cfg("run_as_user", True) else "no")

        # Naming preset text field
        preset_frame = ctk.CTkFrame(body, fg_color="transparent")
        preset_frame.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(preset_frame,
                     text=tr("Naming preset ({name} = folder name)"),
                     font=ctk.CTkFont(size=11), text_color="#aaaaaa",
                     ).pack(anchor="w")
        preset_entry = ctk.CTkEntry(preset_frame, height=28,
                                    font=ctk.CTkFont(size=12))
        preset_entry.insert(0, str(cfg("add_new_preset", "/mnt/{name}")))
        preset_entry.pack(fill="x")

        hint = ctk.CTkLabel(
            body, text=tr("Some settings take effect after reopening the tool."),
            font=ctk.CTkFont(size=11), text_color="#aaaaaa", wraplength=380,
        )
        hint.pack(pady=(4, 0))

        def rev(options, shown):
            for value, label in options.items():
                if label == shown:
                    return value
            return list(options)[0]

        def on_save():
            _CFG["window_position"] = rev(pos_opts, pos_var.get())
            _CFG["ui_scale"] = rev(scale_opts, scale_var.get())
            _CFG["language"] = rev(lang_opts, lang_var.get())
            _CFG["add_new_mode"] = rev(add_opts, add_var.get())
            _CFG["add_new_preset"] = preset_entry.get().strip() or "/mnt/{name}"
            _CFG["new_mount_default"] = rev(newmode_opts, newmode_var.get())
            _CFG["network_scope"] = rev(net_opts, net_var.get())
            _CFG["run_as_user"] = rev(user_opts, user_var.get()) == "yes"
            save_config()
            dlg.destroy()

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", pady=(12, 0), side="bottom")
        ctk.CTkButton(btns, text=tr("Cancel"), width=110, height=32,
                      fg_color="#333333", command=dlg.destroy,
                      ).pack(side="left")
        ctk.CTkButton(btns, text=tr("Save"), width=110, height=32,
                      fg_color="#2ba640", hover_color="#3cc855",
                      command=on_save).pack(side="right")


# ════════════════════════════════════════════════════════════════
#  Entry point
# ════════════════════════════════════════════════════════════════

def _fatal(msg):
    """Show a fatal error (GUI dialog if possible) and exit."""
    log.error(msg)
    try:
        import tkinter as _tk
        root = _tk.Tk()
        root.withdraw()
        messagebox.showerror(APP_TITLE, msg)
        root.destroy()
    except Exception:
        print(f"ERROR: {msg}", file=sys.stderr)
        _notify(msg)
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        prog="docker-shell",
        description=__doc__.splitlines()[0],
    )
    parser.add_argument("folder", help=tr("folder to configure"))
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    args = parser.parse_args()

    target_folder = Path(args.folder).resolve()
    if not target_folder.is_dir():
        _fatal(tr("'{}' is not a valid folder.").format(target_folder))

    err = preflight()
    if err:
        _fatal(err)

    # The sacrificial folder must exist (Q&A3 F6); create it if missing
    if not Path(TEMP_LEER).is_dir():
        try:
            Path(TEMP_LEER).mkdir(parents=True, exist_ok=True)
            log.info("Mask folder created: %s", TEMP_LEER)
        except OSError as e:
            _fatal(tr("Cannot create the mask folder '{}': {}").format(TEMP_LEER, e))
    else:
        # Up to v1.3 masks were writable, so containers may have left files
        # behind — they would show up in every hidden folder
        try:
            polluted = bool(os.listdir(TEMP_LEER))
        except OSError:
            polluted = False
        if polluted:
            msg = tr("The mask folder is not empty — its contents are "
                     "visible in every hidden folder:\n{}").format(TEMP_LEER)
            log.warning(msg)
            _notify(msg)

    app = DockerShellApp(str(target_folder))
    app.mainloop()


if __name__ == "__main__":
    main()
