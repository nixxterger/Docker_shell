#!/usr/bin/env python3
"""Docker-Shell — lightweight Docker management from your file manager.

Right-click a folder -> configure how a running compose container may
access it: network isolation, RAM limit, read-only or masked mounts.
Masking bind-mounts an empty "sacrificial" folder over the real one, so
data stays physically present but invisible to the container (protects
against rm -rf and AI-agent hallucinations).

Everything is written to the project's Compose override file, which
Docker-Shell owns and regenerates from its own state (kept in that file).
The main compose file is only edited by the explicit "Make permanent" and
"Remove share" actions; a copy of the original is kept next to it.

Every change is checked by Compose as the configuration that will really
be active, written under a per-project lock, and undone if it fails.
"""

import argparse
import contextlib
import fcntl
import json
import locale
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    "This container path is not absolute:\n{}":
        "Dieser Container-Pfad ist nicht absolut:\n{}",
    # Project checks, locking, undo
    "More than one Compose project runs from this folder ({}). Docker-Shell cannot tell which one to change.":
        "Aus diesem Ordner laufen mehrere Compose-Projekte ({}). Docker-Shell kann nicht erkennen, welches geändert werden soll.",
    "This project was started with compose files Docker-Shell does not manage:\n{}\n\nOnly projects that run from the default compose file of their folder (plus its override file) can be changed.":
        "Dieses Projekt wurde mit Compose-Dateien gestartet, die Docker-Shell nicht verwaltet:\n{}\n\nÄndern lassen sich nur Projekte, die aus der Standard-Compose-Datei ihres Ordners (plus deren Override-Datei) laufen.",
    "This project has more than one override file:\n{}\n\nCompose only loads the first one. Keep a single override file and try again.":
        "Dieses Projekt hat mehr als eine Override-Datei:\n{}\n\nCompose lädt nur die erste. Behalte eine einzige Override-Datei und versuche es erneut.",
    "This project was started with an env file that no longer exists:\n{}\n\nWithout it Compose would read the project differently. Put the file back (or restart the project without it) and try again.":
        "Dieses Projekt wurde mit einer Env-Datei gestartet, die es nicht mehr gibt:\n{}\n\nOhne sie würde Compose das Projekt anders lesen. Lege die Datei zurück (oder starte das Projekt ohne sie neu) und versuche es erneut.",
    "COMPOSE_FILE is set for this project:\n{}\n\nCompose then reads exactly these files instead of looking for the compose file and its override itself. Docker-Shell adds and removes the override file, and a fixed list cannot follow that. Remove COMPOSE_FILE (environment or .env) and try again.":
        "Für dieses Projekt ist COMPOSE_FILE gesetzt:\n{}\n\nCompose liest dann genau diese Dateien, statt die Compose-Datei und ihr Override selbst zu suchen. Docker-Shell legt die Override-Datei an und entfernt sie wieder – einer festen Liste kann das nicht folgen. Entferne COMPOSE_FILE (Umgebung oder .env) und versuche es erneut.",
    "These files could NOT be put back as they were:\n{}\n\nThe project was not started again. Check the files by hand before you start it.":
        "Diese Dateien konnten NICHT in ihren alten Zustand zurückgesetzt werden:\n{}\n\nDas Projekt wurde nicht erneut gestartet. Prüfe die Dateien von Hand, bevor du es startest.",
    "Docker did not say which project runs from this folder:\n{}\n\nNothing was changed. Try again.":
        "Docker hat nicht mitgeteilt, welches Projekt aus diesem Ordner läuft:\n{}\n\nEs wurde nichts geändert. Versuche es erneut.",
    "This window was opened for the project '{}', but that is not what runs from this folder now ({}).\n\nNothing was changed. Close the window and open it again.":
        "Dieses Fenster wurde für das Projekt '{}' geöffnet, aus diesem Ordner läuft inzwischen aber etwas anderes ({}).\n\nEs wurde nichts geändert. Schließe das Fenster und öffne es erneut.",
    "no project": "kein Projekt",
    "The container this window shows has been replaced since its status was read: the project was changed or restarted in the meantime.\n\nNothing was changed. Check the current status and try again.":
        "Der in diesem Fenster gezeigte Container wurde ersetzt, seit sein Status gelesen wurde: Das Projekt wurde zwischenzeitlich geändert oder neu gestartet.\n\nEs wurde nichts geändert. Prüfe den aktuellen Status und versuche es erneut.",
    "The container path {} of service '{}' is already in use:\n{}\n\nA folder cannot be mounted where something else is mounted. Use another container path for this folder (settings: \"Adding new folders\"), or remove the other share first.":
        "Der Containerpfad {} des Dienstes '{}' ist bereits belegt:\n{}\n\nEin Ordner kann nicht dort eingebunden werden, wo schon etwas anderes eingebunden ist. Verwende einen anderen Containerpfad für diesen Ordner (Einstellungen: \"Neue Ordner aufnehmen\") oder entferne zuerst die andere Freigabe.",
    "Applied — but the container could not be read afterwards. Use 'Back' to reload the status.":
        "Angewendet – der Container konnte danach aber nicht gelesen werden. Mit 'Zurück' den Status neu laden.",
    "The change was applied, but the container could not be read afterwards (it may have stopped right after the start).\n\nWhether it treats this folder as requested is unknown. Use 'Back' to reload the list and check the status.":
        "Die Änderung wurde angewendet, der Container konnte danach aber nicht gelesen werden (möglicherweise hat er sich direkt nach dem Start beendet).\n\nOb er diesen Ordner wie gewünscht behandelt, ist unbekannt. Lade mit 'Zurück' die Liste neu und prüfe den Status.",
    "The change was applied, but the container does not treat this folder as requested.\n\nRequested: {}\nIn the container: {}\n\nA folder above it, or a mount Docker-Shell does not manage, decides here.":
        "Die Änderung wurde angewendet, aber der Container behandelt diesen Ordner nicht wie gewünscht.\n\nGewünscht: {}\nIm Container: {}\n\nHier entscheidet ein Ordner darüber oder eine Einbindung, die Docker-Shell nicht verwaltet.",
    "Another Docker-Shell window is changing this project right now. Try again in a moment.":
        "Ein anderes Docker-Shell-Fenster ändert dieses Projekt gerade. Versuche es gleich noch einmal.",
    "The previous configuration was restored.":
        "Die vorherige Konfiguration wurde wiederhergestellt.",
    "The project files were restored, but the containers could not be started again:\n{}":
        "Die Projektdateien wurden wiederhergestellt, die Container ließen sich aber nicht wieder starten:\n{}",
    "The share cannot be removed completely — the container would still reach the folder through:\n{}\n\nNothing was changed. The entry is probably defined in a place Docker-Shell cannot edit (extends, include).":
        "Die Freigabe lässt sich nicht vollständig entfernen – der Container käme weiterhin an den Ordner über:\n{}\n\nEs wurde nichts geändert. Der Eintrag steht vermutlich an einer Stelle, die Docker-Shell nicht bearbeiten kann (extends, include).",
    # Leftovers of older versions
    "This project has an override file that looks like one written by an older Docker-Shell version — but that cannot be told for sure:\n{}\n\nYes: it is Docker-Shell's, take it over.\nNo: it is mine — move it to\n{}\nuntil \"Reset project\" puts it back.":
        "Dieses Projekt hat eine Override-Datei, die wie die einer älteren Docker-Shell-Version aussieht – sicher erkennen lässt sich das aber nicht:\n{}\n\nJa: Sie stammt von Docker-Shell, übernehmen.\nNein: Sie ist meine – nach\n{}\nverschieben, bis „Projekt zurücksetzen“ sie zurücklegt.",
    "The override file of this project looks like one written by an older Docker-Shell version — but that cannot be told for sure:\n{}\n\nYes: it is Docker-Shell's, remove it.\nNo: it is mine, keep it.":
        "Die Override-Datei dieses Projekts sieht wie die einer älteren Docker-Shell-Version aus – sicher erkennen lässt sich das aber nicht:\n{}\n\nJa: Sie stammt von Docker-Shell, entfernen.\nNein: Sie ist meine, behalten.",
    "The main compose file sets network_mode: none for: {}\n\nA backup made by an older Docker-Shell version does not contain that. If that version switched the network off for you, the entry can be removed from the main compose file now.\n\nRemove it? Choose No if you added it yourself.":
        "Die Haupt-Compose setzt network_mode: none für: {}\n\nEine Sicherung, die eine ältere Docker-Shell-Version angelegt hat, enthält das nicht. Falls diese Version das Netzwerk für dich abgeschaltet hat, kann der Eintrag jetzt aus der Haupt-Compose entfernt werden.\n\nEntfernen? Wähle Nein, wenn du ihn selbst eingetragen hast.",
    "Writable masks": "Beschreibbare Maskierungen",
    "These hidden folders are masked with a WRITABLE mount (created by an older Docker-Shell version):\n\n{}\n\nA container can write into such a mask, and whatever it writes shows up in every other hidden folder.\n\nMake them read-only now? The containers are restarted.":
        "Diese versteckten Ordner sind mit einem BESCHREIBBAREN Mount maskiert (von einer älteren Docker-Shell-Version angelegt):\n\n{}\n\nEin Container kann in eine solche Maske schreiben, und was er schreibt, taucht in jedem anderen versteckten Ordner auf.\n\nJetzt schreibgeschützt machen? Die Container werden neu gestartet.",
    "{} mount points": "{} Einhängepunkte",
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


# Override file names in the order Compose looks for them. Compose loads
# the FIRST one that exists — whatever the main compose file is called
# (compose.yaml next to compose.override.yml is a valid pair).
OVERRIDE_NAMES = ("compose.override.yml", "compose.override.yaml",
                  "docker-compose.override.yml", "docker-compose.override.yaml")


def find_override_files(compose_dir):
    """Existing override files of a project directory, in Compose's lookup
    order. Compose uses the first and ignores the rest (with a warning)."""
    return [Path(compose_dir) / name for name in OVERRIDE_NAMES
            if (Path(compose_dir) / name).is_file()]


def override_path_for(compose_file):
    """Name for a NEW override file (compose.yaml -> compose.override.yaml).
    An existing override file decides instead: see find_override_files."""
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


def _unshare(node):
    """Deep copy that gives every place its own object. PyYAML hands out
    the SAME dict for an anchor and all its aliases (and for merge keys);
    since the dumper writes no aliases, editing one service through such a
    shared object would silently change the others too."""
    if isinstance(node, dict):
        return {key: _unshare(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_unshare(value) for value in node]
    return node


def load_compose_yaml(path):
    """Parse a compose/override file ({} if empty)."""
    with open(path, encoding="utf-8") as f:
        data = yaml.load(f, Loader=_ComposeLoader)  # noqa: S506 (SafeLoader)
    return _unshare(data) if isinstance(data, dict) else {}


def dump_compose_yaml(data):
    return yaml.dump(data, Dumper=_ComposeDumper, default_flow_style=False,
                     sort_keys=False, allow_unicode=True, width=4096)


def _write_atomic(path, data, mode=None):
    """Replace a file in one step, so a crash never leaves it half-written.
    data: text or bytes. mode: permission bits (default: those of the file
    being replaced, or the umask default for a new one).

    A symlink stays a symlink: the file it points to is the one replaced."""
    path = Path(os.path.realpath(str(path)))
    if isinstance(data, str):
        data = data.encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if mode is not None:
            os.chmod(tmp, mode)
        elif path.exists():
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
# Internal folder mode: a subfolder that "Unmask" shows again although the
# main compose file hides it. Rendered as a real mount that follows the
# folder above it; never offered in the UI.
LIFT = "lift"
_MODE_RANK = {"rw": 3, "ro": 2, "main_only": 1, "masked": 0}

# Top-level key in the override (tool state) and in the main compose file
# (container paths of folders that were made permanently hidden).
STATE_KEY = "x-docker-shell"
STATE_VERSION = 2

OVERRIDE_HEADER = (
    "# Generated by Docker-Shell — do not edit by hand, changes are overwritten.\n"
    "# \"Reset project\" in the tool (or deleting this file) returns the\n"
    "# project to its main compose file.\n")

# Copy of the main compose file from before Docker-Shell first rewrote it.
BACKUP_NAME = ".docker_shell_compose_orig"
# The same, made by Docker-Shell <= 1.3. Only those versions also wrote
# network isolation into the main compose file, so only a backup of this
# name can be evidence of that (see legacy_network_services).
LEGACY_BACKUP_NAME = ".docker_shell_compose_bak"
# An override file of the user, set aside while Docker-Shell's own is active
OVERRIDE_BACKUP_NAME = ".docker_shell_override_bak"

LOCK_TIMEOUT = 150   # seconds to wait for another window changing the project
_LABEL = "com.docker.compose."
_UNREADABLE = object()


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


# Compose replaces $VARIABLES in every value of a compose file — also in
# the x- sections. A literal path therefore has to be written with its
# dollar signs doubled, and `docker compose config` prints them doubled.

def _esc(text):
    """Literal text as a compose value."""
    return str(text).replace("$", "$$")


def _unesc(text):
    """Compose value (variables already resolved) as literal text."""
    return str(text).replace("$$", "$")


def _has_variable(text):
    return "$" in str(text).replace("$$", "")


def _volume_entry(source, dest, read_only=False):
    """Compose volume entry that bind-mounts the literal path `source` at
    `dest`. The short "source:dest[:ro]" form where it is unambiguous.

    A path that contains a colon needs the long form — and with it
    `create_host_path: false`: otherwise Compose hands the mount to Docker
    as a "source:dest" string again, which Docker cannot take apart. (The
    host folder always exists here, so nothing is lost by that.)"""
    source, dest = str(source), str(dest)
    if ":" in source or ":" in dest:
        entry = {"type": "bind", "source": _esc(source), "target": _esc(dest)}
        if read_only:
            entry["read_only"] = True
        entry["bind"] = {"create_host_path": False}
        return entry
    return _esc(f"{source}:{dest}" + (":ro" if read_only else ""))


class RestoreError(RuntimeError):
    """Project files could not be put back as they were. `paths`: which;
    `cause`: the error that made the undo necessary, if any."""

    def __init__(self, paths, cause=None):
        self.paths = [str(p) for p in paths]
        self.cause = cause
        text = tr(
            "These files could NOT be put back as they were:\n{}\n\nThe "
            "project was not started again. Check the files by hand before "
            "you start it.").format("\n".join(self.paths))
        super().__init__(f"{cause}\n\n{text}" if cause else text)


class StaleViewError(ValueError):
    """The container a window shows is not the project's container any
    more: what the window displays (and would send) is out of date."""


class ForeignOverrideError(Exception):
    """The project has an override file that Docker-Shell did not write.

    Docker-Shell owns its override file completely (it is regenerated on
    every change), so an existing file of the user must be set aside
    first — and only after asking."""

    def __init__(self, path):
        super().__init__(str(path))
        self.path = Path(path)


class UnclearOverrideError(ForeignOverrideError):
    """The override file has the shape of one written by Docker-Shell
    <= 1.3, but nothing in it proves that — the user could have written the
    same. Whose file it is has to be asked."""


class DockerBackend:
    """All Docker operations via CLI. No docker-py needed.

    What Docker-Shell manages for a project is kept as *state* inside the
    override file (top-level key ``x-docker-shell``): per service the
    configured folders with their mode, the RAM limit and the network
    isolation. The ``services:`` part of the override is rendered from that
    state on every change. Because Compose merges volumes by container
    path, only the managed folders need to appear there — everything else
    keeps coming from the main compose file untouched.

    Every change follows the same path: work out the new files, let
    Compose check exactly the combination that will be active, and only
    then replace them — under a per-project lock, and with the previous
    files put back if anything fails on the way.
    """

    def __init__(self):
        self.uid_gid = f"{os.getuid()}:{os.getgid()}"
        self.lock_timeout = LOCK_TIMEOUT
        self._volume_cache = {}
        self._projects = {}     # compose dir -> how the project is running
        self._pinned = set()    # compose dirs whose project info must not
                                # change under a running change
        self._expected = {}     # compose dir -> the project a running
                                # change was started for
        self._locks = {}        # compose dir -> [fd, depth]
        self._open_tx = set()   # compose dirs with a transaction in progress
        self._claimed = set()   # override files confirmed as Docker-Shell's

    # ── Helpers ────────────────────────────────────────────────

    @staticmethod
    def _run(cmd, timeout=30, cwd=None, stdin=None):
        """subprocess.run wrapper -> (stdout_str, stderr_str, returncode)"""
        try:
            r = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=timeout, cwd=cwd, input=stdin,
            )
            return r.stdout.strip(), r.stderr.strip(), r.returncode
        except subprocess.TimeoutExpired:
            return "", tr("Timeout after {}s").format(timeout), -1
        except FileNotFoundError:
            return "", tr("Docker command not found. Is Docker installed?"), -2

    @staticmethod
    def _backup_path(compose_dir):
        """Copy of the main compose file from before Docker-Shell first
        rewrote it. A copy made by version 1.3 or older keeps that role."""
        legacy = Path(compose_dir) / LEGACY_BACKUP_NAME
        return legacy if legacy.exists() else Path(compose_dir) / BACKUP_NAME

    @staticmethod
    def override_backup_path(compose_dir):
        """Where an override file of the user is kept while Docker-Shell's
        own override is in place."""
        return Path(compose_dir) / OVERRIDE_BACKUP_NAME

    @staticmethod
    def _require_compose_file(compose_dir):
        path = find_compose_file(compose_dir)
        if not path:
            raise FileNotFoundError(
                tr("No compose file found in {}").format(compose_dir))
        return path

    @staticmethod
    def _override_path(compose_dir):
        """The override file Compose loads for this project or, if there is
        none yet, the name a new one gets. None without a compose file."""
        existing = find_override_files(compose_dir)
        if existing:
            return existing[0]
        base = find_compose_file(compose_dir)
        return override_path_for(base) if base else None

    # ── The running project ────────────────────────────────────
    #
    # `docker compose` only talks about the same project as the running
    # containers if it is called the way they were started: same project
    # name, same compose files, same env file, and with the profiles of
    # the services that run. All of that is on the containers' labels.

    @staticmethod
    def _empty_info():
        return {"names": [], "config_files": [], "env_files": [],
                "running": [], "ids": []}

    @staticmethod
    def _note_container(info, data):
        labels = (data.get("Config") or {}).get("Labels") or {}
        name = labels.get(_LABEL + "project")
        if name and name not in info["names"]:
            info["names"].append(name)
        if data.get("Id"):
            info["ids"].append(str(data["Id"]))
        base = labels.get(_LABEL + "project.working_dir") or ""
        for label, field in (("project.config_files", "config_files"),
                             ("project.environment_file", "env_files")):
            for item in (labels.get(_LABEL + label) or "").split(","):
                if item:
                    item = os.path.join(base, item)   # absolute stays as is
                    if item not in info[field]:
                        info[field].append(item)
        service = labels.get(_LABEL + "service")
        if (service and service not in info["running"]
                and (data.get("State") or {}).get("Running")
                and str(labels.get(_LABEL + "oneoff")).lower() != "true"):
            info["running"].append(service)

    def _project_info(self, compose_dir, refresh=False):
        """How the project of this directory is running, from the labels
        of its containers: names, config_files, env_files, running."""
        key = str(compose_dir)
        if key in self._projects and (not refresh or key in self._pinned):
            return self._projects[key]
        info = self._empty_info()
        out, err, rc = self._run(
            ["docker", "ps", "-aq", "--filter",
             f"label={_LABEL}project.working_dir={compose_dir}"])
        if rc != 0:
            # NOT the same as "nothing runs here": without the labels the
            # project would be addressed by a guessed name
            info["error"] = (err or "").strip() or f"docker ps: rc={rc}"
        ids = out.split() if rc == 0 else []
        if ids:
            out, err, rc = self._run(["docker", "inspect"] + ids)
            try:
                items = json.loads(out) if rc == 0 else None
            except ValueError:
                items = None
            if not isinstance(items, list):
                info["error"] = ((err or "").strip()
                                 or f"docker inspect: rc={rc}")
                items = []
            for data in items:
                if isinstance(data, dict):
                    self._note_container(info, data)
        self._projects[key] = info
        return info

    @staticmethod
    def _project_files(compose_dir):
        """The compose files that make up the project: the main file and
        the override Compose loads with it."""
        base = find_compose_file(compose_dir)
        if not base:
            return []
        return [base] + find_override_files(compose_dir)[:1]

    def _compose_cmd(self, compose_dir, *args, files=None, all_profiles=False):
        """`docker compose` command line for the project as it is running.

        The compose files are ALWAYS named (files=None: the project's own).
        Left to itself Compose may read something else — a COMPOSE_FILE
        variable in the environment or in .env replaces the default files,
        override included — and then the configuration that was checked
        would not be the one that is started."""
        info = self._project_info(compose_dir)
        cmd = ["docker", "compose"]
        if len(info["names"]) == 1:
            cmd += ["-p", info["names"][0]]
        for env_file in info["env_files"]:
            cmd += ["--env-file", env_file]
        if all_profiles:
            cmd += ["--profile", "*"]
        if files is None:
            files = self._project_files(compose_dir)
        for path in files:
            cmd += ["-f", str(path)]
        return cmd + list(args)

    def _compose_file_setting(self, compose_dir, info):
        """The files a COMPOSE_FILE variable names for this project (as real
        paths), or None if it is not set. Compose looks in the environment,
        in .env and in the env file the project was started with."""
        out, _, rc = self._run(
            self._compose_cmd(compose_dir, "config", "--environment"),
            timeout=30, cwd=str(compose_dir))
        if rc == 0:
            lines = out.splitlines()
        else:
            # Compose cannot say (too old, not runnable): read the places
            # ourselves. The environment wins, so it comes last.
            lines = []
            for env_file in [Path(compose_dir) / ".env"] + info["env_files"]:
                try:
                    lines += Path(env_file).read_text(
                        encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    pass
            lines += [f"{key}={value}" for key, value in os.environ.items()]
        value, separator = None, os.pathsep
        for line in lines:
            name, found, text = line.strip().partition("=")
            if not found:
                continue
            name = name.strip()
            if name.startswith("export "):
                name = name[len("export "):].strip()
            text = text.strip().strip("'\"")
            if name == "COMPOSE_FILE":
                value = text
            elif name == "COMPOSE_PATH_SEPARATOR" and text:
                separator = text
        if not value:
            return None
        return [os.path.realpath(os.path.join(str(compose_dir), part))
                for part in value.split(separator) if part]

    def _check_project(self, compose_dir):
        """Refuse to change a project that Docker-Shell's files would not
        reach — before anything is written. The project is looked at
        afresh for this (unless a change is already under way): what was
        true when the window opened may not be true any more."""
        base = self._require_compose_file(compose_dir)
        info = self._project_info(compose_dir, refresh=True)
        if info.get("error"):
            raise ValueError(tr(
                "Docker did not say which project runs from this folder:\n"
                "{}\n\nNothing was changed. Try again.").format(
                    info["error"]))
        if len(info["names"]) > 1:
            raise ValueError(tr(
                "More than one Compose project runs from this folder ({}). "
                "Docker-Shell cannot tell which one to change.").format(
                    ", ".join(sorted(info["names"]))))
        expected, shown = self._expected.get(str(compose_dir)) or (None, None)
        if expected and info["names"] != [expected]:
            raise ValueError(tr(
                "This window was opened for the project '{}', but that is "
                "not what runs from this folder now ({}).\n\nNothing was "
                "changed. Close the window and open it again.").format(
                    expected, ", ".join(info["names"]) or tr("no project")))
        if shown and not any(cid.startswith(shown) for cid in info["ids"]):
            # Recreated since the window read it — by another window, or
            # by hand. What the window shows (and what it would leave
            # untouched) describes a container that is gone.
            raise StaleViewError(tr(
                "The container this window shows has been replaced since "
                "its status was read: the project was changed or restarted "
                "in the meantime.\n\nNothing was changed. Check the "
                "current status and try again."))
        allowed = {os.path.realpath(base)} | {
            os.path.realpath(Path(compose_dir) / name)
            for name in OVERRIDE_NAMES}
        other = [f for f in info["config_files"]
                 if os.path.realpath(f) not in allowed]
        if other:
            raise ValueError(tr(
                "This project was started with compose files Docker-Shell "
                "does not manage:\n{}\n\nOnly projects that run from the "
                "default compose file of their folder (plus its override "
                "file) can be changed.").format("\n".join(other)))
        missing = [f for f in info["env_files"] if not os.path.isfile(f)]
        if missing:
            raise ValueError(tr(
                "This project was started with an env file that no longer "
                "exists:\n{}\n\nWithout it Compose would read the project "
                "differently. Put the file back (or restart the project "
                "without it) and try again.").format("\n".join(missing)))
        overrides = find_override_files(compose_dir)
        if len(overrides) > 1:
            raise ValueError(tr(
                "This project has more than one override file:\n{}\n\n"
                "Compose only loads the first one. Keep a single override "
                "file and try again.").format(
                    "\n".join(str(p) for p in overrides)))
        # COMPOSE_FILE replaces Compose's own search for the files with a
        # fixed list. Docker-Shell names its files itself, but the user's
        # own `docker compose up` follows that list: without the override
        # in it the settings are silently gone, and with the override in
        # it the project no longer starts once a reset has removed the
        # file. Neither can be made to work, so such a project is left
        # alone.
        if "compose_file" not in info:
            info["compose_file"] = self._compose_file_setting(compose_dir, info)
        if info["compose_file"] is not None:
            raise ValueError(tr(
                "COMPOSE_FILE is set for this project:\n{}\n\nCompose then "
                "reads exactly these files instead of looking for the "
                "compose file and its override itself. Docker-Shell adds "
                "and removes the override file, and a fixed list cannot "
                "follow that. Remove COMPOSE_FILE (environment or .env) "
                "and try again.").format("\n".join(info["compose_file"])))

    # ── Locking and undo ───────────────────────────────────────

    @contextlib.contextmanager
    def _locked(self, compose_dir):
        """Exclusive access to the project's files across all Docker-Shell
        windows (advisory lock on the project directory)."""
        key = os.path.realpath(str(compose_dir))
        held = self._locks.get(key)
        if held:
            held[1] += 1
            try:
                yield
            finally:
                held[1] -= 1
            return
        fd = os.open(key, os.O_RDONLY)
        try:
            deadline = time.monotonic() + self.lock_timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(tr(
                            "Another Docker-Shell window is changing this "
                            "project right now. Try again in a moment."))
                    time.sleep(0.1)
            self._locks[key] = [fd, 1]
            # What Compose resolved earlier may be out of date by now (a
            # file a service `extends`, an env file): read it again
            self._volume_cache.clear()
            try:
                yield
            finally:
                del self._locks[key]
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    @staticmethod
    def _file_state(path):
        """(symlink target or None, (content, mode) or None) of a path."""
        link = os.readlink(path) if path.is_symlink() else None
        content = None
        if path.is_file():       # follows a symlink
            content = (path.read_bytes(), path.stat().st_mode & 0o7777)
        return link, content

    @classmethod
    def _snapshot(cls, compose_dir):
        """State of every file Docker-Shell may touch in the project."""
        names = (COMPOSE_NAMES + OVERRIDE_NAMES
                 + (BACKUP_NAME, LEGACY_BACKUP_NAME, OVERRIDE_BACKUP_NAME))
        snapshot = {}
        for name in names:
            path = Path(compose_dir) / name
            try:
                snapshot[path] = cls._file_state(path)
            except OSError:
                snapshot[path] = _UNREADABLE
        return snapshot

    def _restore(self, snapshot):
        """Put the files back exactly as they were — a symlink as the same
        symlink, with the file behind it. Returns True if anything had
        changed.

        Every file is tried, and afterwards every file is LOOKED AT: if
        one of them is not what it was, that is a RestoreError — an undo
        that only partly worked must never pass for one that worked."""
        changed = False
        for path, before in snapshot.items():
            if before is _UNREADABLE:
                continue
            link, content = before
            try:
                now_link = os.readlink(path) if path.is_symlink() else None
                if now_link != link:
                    if path.is_symlink() or path.exists():
                        path.unlink()
                    if link is not None:
                        os.symlink(link, path)
                    changed = True
                now = path.read_bytes() if path.is_file() else None
                if content is None:
                    if now is not None:
                        # (behind a link that pointed nowhere: the file it
                        # points to)
                        os.unlink(os.path.realpath(str(path)))
                        changed = True
                elif now != content[0]:
                    _write_atomic(path, content[0], mode=content[1])
                    changed = True
            except OSError:
                log.exception("Could not restore %s", path)
        self._volume_cache.clear()

        failed = []
        for path, before in snapshot.items():
            if before is _UNREADABLE:
                continue
            try:
                now = self._file_state(path)
            except OSError:
                now = _UNREADABLE
            same = now is not _UNREADABLE and now[0] == before[0] and (
                (now[1] is None) == (before[1] is None)
                and (now[1] is None or now[1][0] == before[1][0]))
            if not same:
                failed.append(path)
        if failed:
            log.error("Project files NOT restored: %s", failed)
            raise RestoreError(failed)
        if changed:
            log.info("Project files restored: %s",
                     next(iter(snapshot)).parent if snapshot else "")
        return changed

    def _undo(self, snapshot, error):
        """Restore after `error`. An undo that fails is reported together
        with the error that made it necessary."""
        try:
            self._restore(snapshot)
        except RestoreError as failed:
            cause = error.cause if isinstance(error, RestoreError) else error
            raise RestoreError(failed.paths, cause) from error

    @contextlib.contextmanager
    def _transaction(self, compose_dir):
        """Lock the project; if the block fails, undo every file change it
        made. Nested use joins the outermost transaction."""
        key = os.path.realpath(str(compose_dir))
        with self._locked(compose_dir):
            if key in self._open_tx:
                yield
                return
            snapshot = self._snapshot(compose_dir)
            self._open_tx.add(key)
            try:
                yield
            except BaseException as error:
                self._undo(snapshot, error)
                raise
            finally:
                self._open_tx.discard(key)

    def run_and_apply(self, compose_dir, change=None, override=None,
                      project=None, container=None):
        """Run `change()` — a callable that edits the project through this
        backend — and bring the project up. All or nothing: if the change
        or the start fails, the files are put back as they were and the
        project is started from them again.

        override: what to do with an existing override file first
            "adopt" — it is the user's: set it aside (see
                      adopt_foreign_override)
            "claim" — it was written by an older Docker-Shell: take it over
        project:  name of the Compose project the caller means (the one of
                  the container the window shows). If something else runs
                  from the folder by now, nothing is changed.
        container: ID of the container the caller's view was read from. If
                  the project has replaced it since, nothing is changed
                  (StaleViewError): the view is out of date.

        Returns (success: bool, error_message: str | None). Raises
        ValueError if the change is refused, RestoreError if the files
        could not be put back after a failure.
        """
        key = str(compose_dir)
        with self._locked(compose_dir):
            snapshot = self._snapshot(compose_dir)
            # One look at the running project, and that look stays valid
            # for the check, the start and a possible undo: all three must
            # address the same project in the same way.
            outermost = key not in self._pinned
            if outermost:
                self._project_info(compose_dir, refresh=True)
                self._pinned.add(key)
                self._expected[key] = (project, container)
            try:
                try:
                    self._check_project(compose_dir)
                    if override == "adopt":
                        self.adopt_foreign_override(compose_dir)
                    elif override == "claim":
                        self.claim_override(compose_dir)
                    if change:
                        change()
                except BaseException as error:
                    self._undo(snapshot, error)
                    if isinstance(error, RestoreError) and error.cause:
                        raise error.cause    # the files ARE back by now
                    raise
                success, err = self._up(compose_dir)
                if success:
                    return True, None
                try:
                    changed = self._restore(snapshot)
                except RestoreError as failed:
                    # Starting again from files that are half old and
                    # half new would only add to the damage
                    return False, f"{err}\n\n{failed}"
                if changed:
                    restored, err2 = self._up(compose_dir)
                    if restored:
                        err += "\n\n" + tr(
                            "The previous configuration was restored.")
                    else:
                        err += "\n\n" + tr(
                            "The project files were restored, but the "
                            "containers could not be started again:\n{}"
                            ).format(err2)
                return False, err
            finally:
                if outermost:
                    self._pinned.discard(key)
                    self._expected.pop(key, None)
                    self._projects.pop(key, None)   # the labels changed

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

    def _main_services(self, compose_dir, doc=None):
        """{service name: config dict} as written in the main compose file
        (or in the given compose document)."""
        if doc is None:
            doc = self._main_raw(compose_dir)
        services = doc.get("services")
        if not isinstance(services, dict):
            return {}
        return {str(name): (conf if isinstance(conf, dict) else {})
                for name, conf in services.items()}

    @staticmethod
    def _vol_src_dest(vol):
        """(source, dest) of a volume entry as written (short or long
        syntax, escaped dollar signs undone, variables NOT resolved)."""
        if isinstance(vol, str):
            parts = vol.split(":")
            return _unesc(parts[0]), _unesc(parts[1]) if len(parts) > 1 else ""
        if isinstance(vol, dict):
            return (_unesc(vol.get("source") or ""),
                    _unesc(vol.get("target") or ""))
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

    @staticmethod
    def _model_entry(vol):
        """(type, source, target, read_only) of a volume in the model that
        `docker compose config` prints, or None."""
        if not isinstance(vol, dict) or not vol.get("target"):
            return None
        kind = str(vol.get("type") or "volume")
        source = _unesc(vol.get("source") or "")
        if kind == "bind":
            if not source:
                return None
            try:
                source = str(Path(source).resolve())
            except OSError:
                return None
        return kind, source, _norm_dest(_unesc(vol["target"])), bool(
            vol.get("read_only"))

    def _resolved_volumes(self, compose_dir, path):
        """Bind mounts of one compose file as Compose itself resolves them
        (`docker compose config`): ${VARIABLES}, .env, ~ and relative
        paths come out exactly as at runtime.

        Returns {"binds": [(service, source, target, read_only)],
                 "services": {name: resolved config}} — or None if Compose
        cannot tell."""
        key = str(path)
        info = self._project_info(compose_dir)
        stamp = (self._file_stamp(path),
                 self._file_stamp(Path(compose_dir) / ".env"),
                 tuple(self._file_stamp(f) for f in info["env_files"]))
        cached = self._volume_cache.get(key)
        if cached and cached[0] == stamp:
            return cached[1]

        out, err, rc = self._run(
            self._compose_cmd(compose_dir, "config", "--format", "json",
                              files=[path], all_profiles=True),
            timeout=30, cwd=str(compose_dir))
        result = None
        if rc == 0:
            try:
                services = json.loads(out).get("services") or {}
                binds = []
                for sname, sconf in services.items():
                    for vol in (sconf or {}).get("volumes") or []:
                        entry = self._model_entry(vol)
                        if entry and entry[0] == "bind":
                            binds.append((sname,) + entry[1:])
                result = {"binds": binds, "services": {
                    str(name): (conf if isinstance(conf, dict) else {})
                    for name, conf in services.items()}}
            except (ValueError, AttributeError, TypeError):
                result = None
        elif rc != -2:
            log.warning("docker compose config failed for %s: %s", path,
                        (err.splitlines() or [str(rc)])[-1])
        self._volume_cache[key] = (stamp, result)
        return result

    def _effective_services(self, compose_dir, doc=None, path=None):
        """{service: config} of the main compose file as Compose resolves
        it: with everything a service inherits through `extends`, and with
        the services of included files. What a service "sets itself" has
        to be read from here — the text of the file alone does not show a
        user, a logging driver, a memory limit or a profile that comes
        from somewhere else. Falls back to the file as written.

        doc/path: the main file as it will be, if it is being edited."""
        services = dict(self._main_services(compose_dir, doc))
        path = path or find_compose_file(compose_dir)
        resolved = self._resolved_volumes(compose_dir, path) if path else None
        if resolved:
            services.update(resolved["services"])
        return services

    @staticmethod
    def _raw_entry(compose_dir, vol):
        """(type, source, target, read_only) of a volume entry read without
        Compose's help; None if that needs variables to be resolved."""
        if isinstance(vol, dict):
            kind = str(vol.get("type") or "volume")
            src = str(vol.get("source") or "")
            dest = str(vol.get("target") or "")
        elif isinstance(vol, str):
            parts = vol.split(":")
            if len(parts) < 2:
                return None    # anonymous volume
            src, dest = parts[0], parts[1]
            kind = "bind" if src.startswith(("/", ".", "~")) else "volume"
        else:
            return None
        if not dest or _has_variable(src) or _has_variable(dest):
            return None
        src, dest = _unesc(src), _norm_dest(_unesc(dest))
        if kind == "bind":
            if not src:
                return None
            src = os.path.expanduser(src)
            if not os.path.isabs(src):
                src = str(Path(compose_dir) / src)
            try:
                src = str(Path(src).resolve())
            except OSError:
                return None
        return kind, src, dest, DockerBackend._vol_is_ro(vol)

    def _parsed_binds(self, compose_dir, doc, only=None):
        """Fallback for _resolved_volumes: read the bind mounts straight
        from a compose document. Entries that need variables are skipped."""
        result = []
        for sname, sconf in self._main_services(compose_dir, doc).items():
            if only is not None and sname not in only:
                continue
            for vol in sconf.get("volumes") or []:
                entry = self._raw_entry(compose_dir, vol)
                if entry and entry[0] == "bind":
                    result.append((sname,) + entry[1:])
        return result

    def _file_binds(self, compose_dir, path, quick=False):
        """[(service, source, target, read_only)] — the bind mounts of one
        compose file.

        quick=True skips the call to Compose and reads the file directly —
        good enough for the container list, where one `docker compose
        config` per running project would make the window open slowly."""
        try:
            doc = load_compose_yaml(path)
        except (OSError, yaml.YAMLError):
            doc = {}
        resolved = None if quick else self._resolved_volumes(compose_dir, path)
        if resolved is None:
            return self._parsed_binds(compose_dir, doc)
        # A service Compose left out (older versions do not know the
        # all-profiles wildcard) is read from the file instead
        missing = [name for name in self._main_services(compose_dir, doc)
                   if name not in resolved["services"]]
        return resolved["binds"] + self._parsed_binds(compose_dir, doc, missing)

    def _compose_volumes(self, compose_dir, service_name=None, quick=False,
                         path=None):
        """Bind-mount entries (host_src, container_dest) of the MAIN compose
        file only (never the override). service_name=None -> all services."""
        path = path or find_compose_file(compose_dir)
        if not path:
            log.warning("No compose file in %s", compose_dir)
            return []
        return [(src, dest)
                for sname, src, dest, _ in self._file_binds(compose_dir, path,
                                                            quick)
                if service_name is None or sname == service_name]

    def _resolve_entries(self, compose_dir, doc, service_name):
        """[(entry as written, resolved)] for the volumes of one service of
        a compose document; resolved = (type, source, target, read_only)
        as Compose reads that entry, None if it cannot be told.

        Editing a compose file needs to know which written entry stands
        for which mount — with ${VARIABLES} and relative paths in play only
        Compose can say. Each entry is therefore resolved on its own, as
        the only volume of a throwaway service."""
        services = doc.get("services") if isinstance(doc, dict) else None
        svc = services.get(service_name) if isinstance(services, dict) else None
        raw = list(svc.get("volumes") or []) if isinstance(svc, dict) else []
        if not raw:
            return []
        probe = {"services": {
            f"e{i}": {"image": "scratch", "volumes": [vol]}
            for i, vol in enumerate(raw)}}
        if isinstance(doc.get("volumes"), dict):
            probe["volumes"] = doc["volumes"]
        out, _, rc = self._run(
            self._compose_cmd(compose_dir, "config", "--format", "json",
                              files=["-"]),
            timeout=30, cwd=str(compose_dir), stdin=dump_compose_yaml(probe))
        resolved = {}
        if rc == 0:
            try:
                model = json.loads(out).get("services") or {}
                for i in range(len(raw)):
                    vols = (model.get(f"e{i}") or {}).get("volumes") or []
                    if len(vols) == 1:
                        resolved[i] = self._model_entry(vols[0])
            except (ValueError, AttributeError, TypeError):
                resolved = {}
        return [(vol, resolved.get(i) or self._raw_entry(compose_dir, vol))
                for i, vol in enumerate(raw)]

    @staticmethod
    def _noted_mapping(doc, service_name):
        """[(host folder, container path)] as noted under ``x-docker-shell``
        in a main compose document."""
        pairs = []
        meta = doc.get(STATE_KEY)
        masked = meta.get("masked") if isinstance(meta, dict) else None
        entries = masked.get(service_name) if isinstance(masked, dict) else None
        if isinstance(entries, dict):
            for host, dests in entries.items():
                for dest in dests if isinstance(dests, list) else [dests]:
                    if dest:
                        pairs.append((str(host), _norm_dest(_unesc(dest))))
        return pairs

    def _main_mapping(self, compose_dir, service_name, doc=None, path=None,
                      quick=False):
        """[(host folder, container path)] of folders that the main compose
        file hides permanently. It mounts the sacrificial folder at those
        paths, so the real folder is not visible in its volumes list any
        more and has to be remembered separately (``x-docker-shell``)."""
        if doc is None:
            doc = self._main_raw(compose_dir)
        pairs = self._noted_mapping(doc, service_name)

        # Docker-Shell <= 1.3 left no such note when it hid a folder
        # permanently. The copy of the original compose file still shows
        # what was mounted at that container path.
        path = path or find_compose_file(compose_dir)
        backup = self._backup_path(compose_dir)
        if path and backup.is_file():
            known = {dest for _, dest in pairs}
            hidden = [dest for sname, src, dest, _
                      in self._file_binds(compose_dir, path, quick)
                      if sname == service_name and is_mask_source(src)
                      and dest not in known]
            if hidden:
                for sname, src, dest, _ in self._file_binds(
                        compose_dir, backup, quick):
                    if (sname == service_name and dest in hidden
                            and not is_mask_source(src)):
                        pairs.append((src, dest))
        return pairs

    # ── Container path resolution ──────────────────────────────

    @staticmethod
    def _derive(src, dest, target):
        """Container path of the host folder `target` through the mount
        src -> dest; None if that mount does not contain it."""
        try:
            rel = target.relative_to(Path(str(src)))
        except ValueError:
            return None
        dest = _norm_dest(dest)
        if rel.as_posix() == ".":
            return dest
        return f"{dest.rstrip('/')}/{rel.as_posix()}"

    @classmethod
    def _dests_of(cls, pairs, target):
        """ALL container paths under which the host folder `target` is
        visible, given (host, dest) mounts. A folder can be mounted more
        than once, and it is also reachable through every mount of a
        folder above it. Exact mounts come first, then the closest parent.

        A path is left out if a deeper mount puts something else there."""
        pairs = [(Path(str(s)), _norm_dest(d)) for s, d in pairs if s and d]
        pairs.sort(key=lambda p: (p[0] != target, -len(p[0].parts)))
        found = []
        for src, dest in pairs:
            derived = cls._derive(src, dest, target)
            if not derived or derived in found:
                continue
            shadowed = any(
                len(d2) > len(dest)
                and (d2 == derived or _is_under(derived, d2))
                and cls._derive(s2, d2, target) != derived
                for s2, d2 in pairs)
            if not shadowed:
                found.append(derived)
        return found

    def resolve_container_dests(self, compose_dir, service_name, host_folder,
                                quick=False):
        """Container paths of the host folder according to the main compose
        file (also for subpaths of a mounted volume). [] if unknown.

        Deliberately NOT from docker inspect: while a folder is masked, the
        live mount points to the sacrificial folder and the mapping would
        be lost. The main compose file stays stable."""
        target = Path(str(host_folder)).resolve()
        pairs = [(src, dest)
                 for src, dest in self._compose_volumes(compose_dir,
                                                        service_name,
                                                        quick=quick)
                 if not is_mask_source(src)]
        pairs += self._main_mapping(compose_dir, service_name, quick=quick)
        return self._dests_of(pairs, target)

    def resolve_container_dest(self, compose_dir, service_name, host_folder,
                               quick=False):
        """First container path of the host folder, or None."""
        dests = self.resolve_container_dests(compose_dir, service_name,
                                             host_folder, quick=quick)
        return dests[0] if dests else None

    @classmethod
    def _state_dests(cls, state, service_name, target):
        """Container paths of a folder Docker-Shell manages itself (state
        in the override) — this is what keeps folders that are not in the
        main compose file resolvable while they are masked."""
        svc = state["services"].get(service_name) or {}
        pairs = [(info.get("host"), dest)
                 for dest, info in (svc.get("folders") or {}).items()]
        # Only THIS service's folders. Container paths are a matter of
        # each service: what is /work in one of them can be something
        # else in the next.
        return cls._dests_of(pairs, target)

    def _known_dests(self, compose_dir, service_name, state, target,
                     quick=False):
        """Every container path under which the configuration lets the
        container reach the host folder: those of the main compose file
        AND those of the folders Docker-Shell manages. A folder can be in
        both, at different paths — one of them alone is not the answer."""
        dests = self.resolve_container_dests(compose_dir, service_name,
                                             target, quick=quick)
        for dest in self._state_dests(state, service_name, target):
            if dest not in dests:
                dests.append(dest)
        return dests

    def resolve_dest_any(self, compose_dir, service_name, host_folder,
                         quick=False):
        """Container path of the host folder: main compose first, then the
        folders managed by Docker-Shell. None if unknown."""
        target = Path(str(host_folder)).resolve()
        dests = self._known_dests(compose_dir, service_name,
                                  self._read_state(compose_dir), target,
                                  quick=quick)
        return dests[0] if dests else None

    @classmethod
    def _live_dests(cls, mounts, target):
        """Container paths under which the host folder is bind-mounted in
        the running container right now (docker inspect). Last resort for
        mounts the compose file does not explain; the sacrificial folder
        never counts."""
        pairs = []
        for m in mounts or []:
            if m.get("Type") not in (None, "bind"):
                continue
            src = m.get("Source") or ""
            if not src or is_mask_source(src):
                continue
            try:
                pairs.append((str(Path(src).resolve()), m.get("Destination")))
            except OSError:
                continue
        return cls._dests_of(pairs, target)

    # ── State (stored in the override file) ────────────────────

    @staticmethod
    def _empty_state():
        return {"services": {}}

    def _read_override(self, compose_dir):
        """(path, parsed dict) of the override file, or (None, {})."""
        ov_path = self._override_path(compose_dir)
        if not ov_path:
            return None, {}
        if not ov_path.exists():
            return ov_path, {}
        return ov_path, load_compose_yaml(ov_path)

    def _has_legacy_shape(self, data):
        """Could Docker-Shell <= 1.3 have written this override? Those
        files hold exactly the keys the tool generated, with the user's
        own UID/GID and its fixed logging block."""
        services = data.get("services")
        if not isinstance(services, dict) or not services:
            return False
        if not set(data) <= {"services", STATE_KEY}:
            return False
        meta = data.get(STATE_KEY)
        if meta is not None and not (isinstance(meta, dict)
                                     and set(meta) <= {"mounts"}):
            return False
        for conf in services.values():
            if not isinstance(conf, dict):
                return False
            if not set(conf) <= {"user", "logging", "volumes", "deploy"}:
                return False
            if str(conf.get("user")) != self.uid_gid \
                    or conf.get("logging") != _logging_default():
                return False
            volumes = conf.get("volumes", [])
            if not isinstance(volumes, list) \
                    or not all(isinstance(v, str) for v in volumes):
                return False
            deploy = conf.get("deploy")
            if deploy is not None:
                try:
                    limits = deploy["resources"]["limits"]
                    if (set(deploy) != {"resources"}
                            or set(deploy["resources"]) != {"limits"}
                            or set(limits) != {"memory"}):
                        return False
                except (KeyError, TypeError):
                    return False
        return True

    def _has_legacy_proof(self, data):
        """Something only Docker-Shell writes: its own top-level key, or a
        mount of the sacrificial folder."""
        if STATE_KEY in data:
            return True
        for conf in data["services"].values():
            for vol in conf.get("volumes") or []:
                if is_mask_source(os.path.expanduser(self._vol_src_dest(vol)[0])):
                    return True
        return False

    def _classify_override(self, data, path=None):
        """'empty' | 'current' | 'legacy' | 'unclear' | 'foreign'

        current: written by this version (state marker).
        legacy:  written by Docker-Shell <= 1.3, beyond doubt.
        unclear: looks like a <= 1.3 file, but the user could have written
                 the very same — never treated as ours without asking.
        """
        if not data:
            return "empty"
        meta = data.get(STATE_KEY)
        if isinstance(meta, dict) and isinstance(meta.get("version"), int) \
                and meta["version"] >= STATE_VERSION:
            return "current"
        if not self._has_legacy_shape(data):
            return "foreign"
        if self._has_legacy_proof(data):
            return "legacy"
        if path is not None and os.path.realpath(str(path)) in self._claimed:
            return "legacy"
        return "unclear"

    def override_kind(self, compose_dir):
        """(kind, path) of the project's override file — see
        _classify_override; ('none', path or None) if there is no file."""
        ov_path = self._override_path(compose_dir)
        if not ov_path or not ov_path.exists():
            return "none", ov_path
        try:
            return self._classify_override(load_compose_yaml(ov_path),
                                           ov_path), ov_path
        except (OSError, yaml.YAMLError):
            return "foreign", ov_path

    def _load_state(self, compose_dir, strict=True):
        """State of the project.

        strict (for changes): raises ForeignOverrideError if the override
        file is not Docker-Shell's, UnclearOverrideError if that cannot be
        told. Not strict (for display): such a file is only read."""
        ov_path = self._override_path(compose_dir)
        if not ov_path or not ov_path.exists():
            return self._empty_state()
        try:
            data = load_compose_yaml(ov_path)
        except (OSError, yaml.YAMLError) as e:
            log.warning("Cannot read %s: %s", ov_path, e)
            if strict:
                raise ForeignOverrideError(ov_path) from e
            return self._empty_state()
        kind = self._classify_override(data, ov_path)
        if kind == "current":
            return self._state_from_meta(data[STATE_KEY])
        if kind == "legacy" or (kind == "unclear" and not strict):
            return self._migrate_legacy(compose_dir, data)
        if kind == "unclear":
            raise UnclearOverrideError(ov_path)
        if kind == "foreign" and strict:
            raise ForeignOverrideError(ov_path)
        return self._empty_state()

    def _read_state(self, compose_dir):
        """_load_state for read-only use: a foreign override simply means
        'nothing managed yet'."""
        return self._load_state(compose_dir, strict=False)

    def claim_override(self, compose_dir):
        """The user confirmed that the override file was written by an
        older Docker-Shell: treat it as ours from now on."""
        ov_path = self._override_path(compose_dir)
        if ov_path:
            self._claimed.add(os.path.realpath(str(ov_path)))

    def adopt_foreign_override(self, compose_dir):
        """Set the user's own override file aside so Docker-Shell can write
        its own in its place. Docker-Shell's file keeps the name, and the
        user's file comes back under it as soon as Docker-Shell's is no
        longer needed ("Reset project"). Returns the backup path."""
        self._require_compose_file(compose_dir)
        ov_path = self._override_path(compose_dir)
        backup = self.override_backup_path(compose_dir)
        if backup.exists():
            raise FileExistsError(str(backup))
        with self._transaction(compose_dir):
            os.replace(str(ov_path), str(backup))
            _write_atomic(ov_path, OVERRIDE_HEADER + dump_compose_yaml(
                {STATE_KEY: {"version": STATE_VERSION}}))
        log.info("Existing override set aside: %s -> %s", ov_path, backup)
        return backup

    def _state_from_meta(self, meta):
        state = self._empty_state()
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
                if isinstance(info, dict) \
                        and info.get("mode") in MOUNT_MODE_IDS + (LIFT,):
                    svc["folders"][_norm_dest(dest)] = {
                        "host": (_unesc(info["host"])
                                 if info.get("host") else None),
                        "mode": str(info["mode"]),
                    }
            state["services"][str(sname)] = svc
        return state

    @staticmethod
    def _state_to_meta(state):
        meta = {"version": STATE_VERSION}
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
                    dest: {"host": (_esc(info["host"])
                                    if info.get("host") else None),
                           "mode": info["mode"]}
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
        # <= 1.3 kept ONE list "host folder -> container path" for the
        # whole project. It is only used here, to name the folder behind a
        # mask — and only after the service's own compose file: the same
        # container path can be something else in another service.
        noted = [(str(host), _norm_dest(dest))
                 for host, dest in (meta.get("mounts") or {}).items()]

        for sname, conf in data["services"].items():
            sname = str(sname)
            known = [(src, dest) for src, dest
                     in self._compose_volumes(compose_dir, sname)
                     if not is_mask_source(src)]
            known += self._main_mapping(compose_dir, sname)
            known += noted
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
        modes = {}
        masked_roots = [d for d in main_masks if d not in folders]
        for dest in sorted(folders, key=lambda d: (d.count("/"), d)):
            if any(dest == root or _is_under(dest, root)
                   for root in masked_roots):
                continue
            info = folders[dest]
            host, mode = info.get("host"), info["mode"]
            if mode == LIFT:
                # Shown again by "Unmask": follows the nearest folder above
                # it. Without one (or without the host folder — Docker
                # would create it as root) the main file's mask stays.
                if dest not in main_masks:
                    continue    # the main file does not hide it any more
                above = [d for d in modes if _is_under(dest, d)]
                parent_mode = modes[max(above, key=len)] if above else None
                if parent_mode in ("rw", "ro") and host and Path(host).is_dir():
                    entries[dest] = _volume_entry(host, dest,
                                                  parent_mode == "ro")
                    modes[dest] = parent_mode
                else:
                    masked_roots.append(dest)
                continue
            modes[dest] = mode
            if mode == "masked" or not host:
                entries[dest] = _volume_entry(TEMP_LEER, dest, True)
                masked_roots.append(dest)
            elif mode in ("ro", "main_only"):
                entries[dest] = _volume_entry(host, dest, True)
                if mode == "main_only":
                    for name in self._subfolders(host):
                        sub = f"{dest.rstrip('/')}/{name}"
                        entries.setdefault(
                            sub, _volume_entry(TEMP_LEER, sub, True))
            else:
                entries[dest] = _volume_entry(host, dest)
        return list(entries.values())

    def _render_override(self, compose_dir, state, main_doc=None,
                         main_file=None):
        """Complete override document for the state, or None if there is
        nothing to manage (the file is removed then). main_doc/main_file:
        the main compose file as it will be after the change, if it is
        being edited in the same step."""
        main_services = self._effective_services(compose_dir, main_doc,
                                                 main_file)
        services = {}
        for sname, svc in state["services"].items():
            main_svc = main_services.get(sname, {})
            out = {}
            if svc.get("managed"):
                # Safety defaults — never on top of what the project sets
                # (itself or through `extends`)
                if cfg("run_as_user", True) and main_svc.get("user") is None:
                    out["user"] = self.uid_gid
                if main_svc.get("logging") is None:
                    out["logging"] = _logging_default()

            network = svc.get("network")
            if network == "none":
                if main_svc.get("network_mode") != "none":
                    out["network_mode"] = "none"
                if main_svc.get("networks") is not None:
                    # network_mode and networks are mutually exclusive
                    out["networks"] = RESET
            elif network == "default" and main_svc.get("network_mode") == "none":
                out["network_mode"] = RESET

            main_masks = [dest for src, dest
                          in self._compose_volumes(compose_dir, sname,
                                                   path=main_file)
                          if is_mask_source(src)]
            volumes = self._render_volumes(svc.get("folders") or {},
                                           main_masks)
            if volumes:
                out["volumes"] = volumes

            ram = svc.get("ram")
            if ram:
                has_mem_limit = main_svc.get("mem_limit") is not None
                has_deploy_limit = (
                    ((main_svc.get("deploy") or {}).get("resources") or {})
                    .get("limits") or {}).get("memory") is not None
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

    # ── Checking and writing ───────────────────────────────────

    @staticmethod
    @contextlib.contextmanager
    def _candidate(compose_dir, text):
        """Temporary file inside the project directory (so relative paths
        and .env resolve exactly as for the real files)."""
        fd, tmp = tempfile.mkstemp(dir=str(compose_dir),
                                   prefix=".docker_shell_candidate_",
                                   suffix=".yml")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            yield tmp
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def _check_files(self, compose_dir, files):
        """Let Compose check a set of compose files as one configuration.
        Only a check that ran AND passed lets a change through (a timeout
        or a missing Compose is not a pass). Returns the resolved model."""
        out, err, rc = self._run(
            self._compose_cmd(compose_dir, "config", "--format", "json",
                              files=files, all_profiles=True),
            timeout=30, cwd=str(compose_dir))
        if rc != 0:
            raise ValueError(
                tr("Compose rejects this configuration:\n{}").format(
                    err or rc))
        try:
            model = json.loads(out)
        except ValueError:
            model = None
        return model if isinstance(model, dict) else None

    def _keep_backup(self, compose_dir, path):
        """Keep a copy of the main compose file from before Docker-Shell
        first rewrites it."""
        backup = self._backup_path(compose_dir)
        if not backup.exists():
            shutil.copy2(path, backup)
            log.info("Backup created: %s", backup)

    def _commit(self, compose_dir, state, main=None, verify=None):
        """Write the override rendered from `state` and — if given — the
        edited main compose document `main`.

        Before any file is replaced, Compose checks exactly the files that
        will be active afterwards, as one configuration. `verify(model)`
        may inspect the resolved result and raise to stop the change."""
        base = self._require_compose_file(compose_dir)
        ov_path = self._override_path(compose_dir)
        user_override = self.override_backup_path(compose_dir)
        with self._transaction(compose_dir), contextlib.ExitStack() as stack:
            main_text = main_file = None
            if main is not None:
                main_text = dump_compose_yaml(main)
                main_file = stack.enter_context(
                    self._candidate(compose_dir, main_text))
            doc = self._render_override(compose_dir, state, main_doc=main,
                                        main_file=main_file)
            files = [main_file or base]
            ov_text = None
            if doc is not None:
                ov_text = OVERRIDE_HEADER + dump_compose_yaml(doc)
                files.append(stack.enter_context(
                    self._candidate(compose_dir, ov_text)))
            elif user_override.exists():
                files.append(user_override)   # comes back when ours goes
            model = self._check_files(compose_dir, files)
            if verify:
                verify(model)

            if main_text is not None:
                self._keep_backup(compose_dir, base)
                _write_atomic(base, main_text)
                log.info("Main compose file written: %s", base)
            if ov_text is not None:
                _write_atomic(ov_path, ov_text)
                log.info("Override written: %s", ov_path)
            else:
                if ov_path.exists():
                    ov_path.unlink()
                    log.info("Override removed (nothing managed): %s", ov_path)
                if user_override.exists():
                    os.replace(str(user_override), str(ov_path))
                    log.info("Original override restored: %s", ov_path)
            self._volume_cache.clear()
        return model

    # ── Orphaned and writable masks ────────────────────────────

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
        known += self._main_mapping(compose_dir, service_name)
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
        with self._transaction(compose_dir):
            state = self._load_state(compose_dir)
            folders = (state["services"].get(service_name) or {}).get("folders") or {}
            for dest, _ in orphans:
                folders.pop(dest, None)   # folders hidden on their own
            # sub-masks of 'main folder only' are regenerated from the folder
            # as it is now, so the deleted ones simply disappear
            self._commit(compose_dir, state)
        log.info("Removed %d orphaned mask(s)", len(orphans))
        return len(orphans)

    def find_writable_masks(self, compose_dir):
        """{service: [container paths]} where the sacrificial folder is
        mounted WRITABLE in the configuration that is active right now.

        Docker-Shell <= 1.3 created masks that way. A container can write
        into such a mask, and whatever it writes shows up in every hidden
        folder of every container."""
        if not find_compose_file(compose_dir):
            return {}
        out, _, rc = self._run(
            self._compose_cmd(compose_dir, "config", "--format", "json",
                              all_profiles=True),
            timeout=30, cwd=str(compose_dir))
        if rc != 0:
            return {}
        try:
            services = json.loads(out).get("services") or {}
        except (ValueError, AttributeError):
            return {}
        found = {}
        for sname, sconf in services.items():
            for vol in (sconf or {}).get("volumes") or []:
                entry = self._model_entry(vol)
                if entry and entry[0] == "bind" and is_mask_source(entry[1]) \
                        and not entry[3]:
                    found.setdefault(sname, []).append(entry[2])
        return found

    def harden_masks(self, compose_dir):
        """Make every mask of the project read-only: entries in the main
        compose file are rewritten, an override of an older version is
        regenerated. Returns the number of main-file entries changed (the
        caller applies afterwards)."""
        count = 0
        with self._transaction(compose_dir):
            self._check_project(compose_dir)
            state = self._load_state(compose_dir)
            _, compose = self._main_for_edit(compose_dir)
            edited = False
            for sname, svc in self._main_services(compose_dir, compose).items():
                volumes = []
                changed = False
                for raw, resolved in self._resolve_entries(
                        compose_dir, compose, sname):
                    if (resolved and resolved[0] == "bind"
                            and is_mask_source(resolved[1])
                            and not resolved[3]):
                        raw = _volume_entry(TEMP_LEER, resolved[2], True)
                        changed = True
                        count += 1
                    volumes.append(raw)
                if changed:
                    svc["volumes"] = volumes
                    edited = True
                # Those versions left no note which folder a permanent mask
                # hides; only the backup knows. Write it down while it does.
                noted = {dest for _, dest
                         in self._noted_mapping(compose, sname)}
                for host, dest in self._main_mapping(compose_dir, sname):
                    if dest not in noted:
                        hidden = self._child_dict(self._child_dict(
                            self._child_dict(compose, STATE_KEY), "masked"),
                            sname)
                        previous = hidden.get(host)
                        if previous is None:
                            hidden[host] = _esc(dest)
                        else:
                            hidden[host] = (
                                previous if isinstance(previous, list)
                                else [previous]) + [_esc(dest)]
                        noted.add(dest)
                        edited = True
            self._commit(compose_dir, state, main=compose if edited else None)
        return count

    # ── Container scan ─────────────────────────────────────────

    def scan_containers(self, target_folder=None):
        """Find running containers.

        Returns list of dicts:
            {id, name, service_name, compose_dir | None, project, warning,
             new_mount}
        """
        out, err, rc = self._run(["docker", "ps", "--format", "{{.ID}}"])
        if rc != 0:
            log.error("docker ps failed: %s", err)
            return []
        ids = out.split()
        if not ids:
            return []
        out, _, _ = self._run(["docker", "inspect"] + ids)
        try:
            items = json.loads(out)
        except ValueError:
            items = []
        if not isinstance(items, list):
            items = []

        # How each project is running (see _compose_cmd)
        projects = {}
        for data in items:
            labels = (data.get("Config") or {}).get("Labels") or {}
            compose_dir = labels.get(_LABEL + "project.working_dir")
            if compose_dir:
                self._note_container(
                    projects.setdefault(compose_dir, self._empty_info()), data)
        self._projects.update(projects)

        target = Path(target_folder).resolve() if target_folder else None
        containers = []
        for data in items:
            cid = str(data.get("Id") or "")[:12]
            name = (data.get("Name") or "").lstrip("/")
            labels = (data.get("Config") or {}).get("Labels") or {}
            compose_dir = labels.get(_LABEL + "project.working_dir")
            service_name = labels.get(_LABEL + "service", name)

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
                is_known = target is not None and bool(
                    self._live_dests(data.get("Mounts"), target)
                    or self.resolve_dest_any(compose_dir, service_name,
                                             target, quick=True))
                containers.append({
                    "id": cid,
                    "name": name,
                    "service_name": service_name,
                    "compose_dir": compose_dir,
                    # the project this container belongs to — a change
                    # made for it must not reach another one
                    "project": labels.get(_LABEL + "project"),
                    "warning": False,
                    "new_mount": target is not None and not is_known,
                })

        return containers

    # ── Status ─────────────────────────────────────────────────

    @staticmethod
    def _dest_view(mounts, target_dest, state_mode, explicit_masks):
        """What the running container shows at ONE container path of the
        folder: mode, inheritance, the mount entries behind it."""
        base = parent = None
        sub_masks = []
        for m in mounts:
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
            "dest": target_dest,
            "mount_mode": mode,
            "mounts": mount_entries,
            "inherited": inherited,
            "has_parent_mount": parent is not None,
            "hidden_subfolders": len(sub_masks) if mode in ("rw", "ro") else 0,
        }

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
            dests             all its container paths (a folder can be
                              mounted more than once)
            mount_points      how many of them exist in the container
            live_dest(s)      paths that only the running container
                              knows (neither compose file nor state)

        With several mount points the most permissive one is reported: the
        question is what the container CAN do with the folder.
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
        # The compose files (and what they extend or include) may have
        # changed since the last look
        self._volume_cache.clear()

        is_isolated = hc.get("NetworkMode", "default") == "none"
        mem_bytes = hc.get("Memory") or 0
        memory_gb = max(1, round(mem_bytes / GIB)) if mem_bytes > 0 else 0

        # Stable container paths: main compose file, then Docker-Shell's
        # own state. The live mount source is useless as a key while the
        # folder is masked (it is the sacrificial folder then) and only
        # serves as a last resort.
        real_target = Path(str(target_folder)).resolve()
        live_dests = []
        folders = {}
        explicit_masks = set()
        if compose_dir and service_name:
            state = self._read_state(compose_dir)
            dests = self._known_dests(compose_dir, service_name, state,
                                      real_target)
            # ... plus what the running container shows beyond that: a
            # mount nobody wrote down is still a way to the folder
            live_dests = [d for d in self._live_dests(mounts, real_target)
                          if d not in dests]
            dests = dests + live_dests
            if not dests:
                # Genuinely new folder: the dest it WOULD get on apply
                dests = [default_new_dest(target_folder)]
            folders = (state["services"].get(service_name) or {}).get("folders") or {}
            explicit_masks = {d for d, info in folders.items()
                              if info["mode"] == "masked"}
            explicit_masks |= {dest for _, dest in self._main_mapping(
                compose_dir, service_name)}
        else:
            dests = self._live_dests(mounts, real_target)

        dests = [_norm_dest(d) for d in dests]
        views = [self._dest_view(mounts, dest,
                                 (folders.get(dest) or {}).get("mode"),
                                 explicit_masks)
                 for dest in dests]
        mounted = [v for v in views if v["mount_mode"] is not None]
        if mounted:
            view = max(mounted, key=lambda v: _MODE_RANK[v["mount_mode"]])
        elif views:
            view = views[0]
        else:
            view = self._dest_view([], None, None, explicit_masks)

        return {
            "is_isolated": is_isolated,
            "memory_gb": memory_gb,
            "memory_bytes": mem_bytes,
            "mounts": view["mounts"],
            "mount_mode": view["mount_mode"],
            "inherited": view["inherited"],
            # through ANY of its paths: such a folder has no share of its
            # own that could be removed completely
            "has_parent_mount": any(v["has_parent_mount"]
                                    for v in mounted or [view]),
            "hidden_subfolders": view["hidden_subfolders"],
            "dest": dests[0] if dests else None,
            "dests": dests,
            "mount_points": len(mounted),
            "live_dest": live_dests[0] if live_dests else None,
            "live_dests": live_dests,
        }

    # ── Changing the configuration ─────────────────────────────

    @staticmethod
    def _ram_value(config):
        """RAM setting of a config dict as state value: compose memory
        string, "off" for no limit — or None if the config says nothing
        about RAM (the window did not touch it; what is set stays)."""
        if "ram_limit_gb" not in config and "ram_limit_bytes" not in config:
            return None
        exact = config.get("ram_limit_bytes")
        if exact and exact > 0:
            return format_memory(int(exact))
        gb = config.get("ram_limit_gb") or 0
        return f"{int(gb)}G" if gb > 0 else "off"

    def _dest_owners(self, compose_dir, service_name, state):
        """What the configuration of ONE service puts at its container
        paths: ({path: owner} of the main compose file, {path: owner} of
        the folders Docker-Shell manages). The owner is a host folder —
        or, for a named volume or a tmpfs, a name no folder has."""
        main = {}
        path = find_compose_file(compose_dir)
        resolved = self._resolved_volumes(compose_dir, path) if path else None
        if resolved and service_name in resolved["services"]:
            entries = [self._model_entry(vol) for vol in
                       resolved["services"][service_name].get("volumes") or []]
        else:
            entries = [self._raw_entry(compose_dir, vol) for vol in
                       self._main_services(compose_dir).get(service_name, {})
                       .get("volumes") or []]
        for entry in entries:
            if not entry:
                continue
            kind, source, dest, _ = entry
            if kind != "bind":
                main[dest] = f"({kind}) {source}".rstrip()
            elif not is_mask_source(source):
                main[dest] = source
        for host, dest in self._main_mapping(compose_dir, service_name):
            main[_norm_dest(dest)] = str(host)    # hidden there for good
        folders = (state["services"].get(service_name) or {}).get("folders") or {}
        managed = {dest: info["host"] for dest, info in folders.items()
                   if info.get("host")}
        return main, managed

    def _target_dests(self, compose_dir, service_name, state, target, config,
                      claim=False):
        """Container paths an action on the target folder has to cover —
        every path under which the container can reach it.

        claim=True: the folder is going to be (re)mounted at these paths.
        A path at which this service has ANOTHER folder (or a volume) is
        never taken over: a new folder is refused there, and a path that
        only the running container still shows is left out."""
        dests = self._known_dests(compose_dir, service_name, state, target)
        live = [d for d in (_norm_dest(d) for d in config.get("live_dests") or [])
                if d not in dests]

        me = os.path.realpath(str(target))
        owners = (self._dest_owners(compose_dir, service_name, state)
                  if claim else ())

        def taken_by(dest):
            for owner in (o.get(dest) for o in owners):
                if owner and (not owner.startswith("/")
                              or os.path.realpath(owner) != me):
                    return owner
            return None

        # The configuration puts something else there by now; the mount
        # the container still shows goes away with the restart
        live = [d for d in live if not taken_by(d)]

        new = []
        if not dests and not live:
            new = [_norm_dest(config.get("new_dest")
                              or default_new_dest(target))]
        result = []
        for dest in dests + live + new:
            if not dest.startswith("/"):
                raise ValueError(tr(
                    "This container path is not absolute:\n{}").format(dest))
            other = taken_by(dest)
            if other:
                raise ValueError(tr(
                    "The container path {} of service '{}' is already in "
                    "use:\n{}\n\nA folder cannot be mounted where "
                    "something else is mounted. Use another container path "
                    "for this folder (settings: \"Adding new folders\"), or "
                    "remove the other share first.").format(
                        dest, service_name, other))
            if dest not in result:
                result.append(dest)
        return result

    def _set_folder_state(self, compose_dir, state, service_name, target,
                          mode, config):
        """Record the target folder's new settings in the state. Returns
        its container paths."""
        dests = self._target_dests(compose_dir, service_name, state, target,
                                   config, claim=True)
        svc = state["services"].setdefault(service_name, {"folders": {}})
        svc["managed"] = True
        folders = svc.setdefault("folders", {})
        unmask = bool(config.get("reset_subtree"))
        main_masks = ([dest for src, dest
                       in self._compose_volumes(compose_dir, service_name)
                       if is_mask_source(src)] if unmask else [])
        for dest in dests:
            for sub in [d for d in folders if _is_under(d, dest)]:
                # "Unmask" forgets the individual settings of subfolders;
                # folders it showed again earlier do not survive a parent
                # that hides its subfolders
                if unmask or (folders[sub]["mode"] == LIFT
                              and mode in ("masked", "main_only")):
                    del folders[sub]
            folders[dest] = {"host": str(target), "mode": mode}
            for mask in main_masks:
                # ... and it also shows the folders below that the MAIN
                # compose file hides (until the next reset)
                if _is_under(mask, dest):
                    rel = mask[len(dest.rstrip("/")) + 1:]
                    folders[mask] = {"host": str(target / rel), "mode": LIFT}
        ram = self._ram_value(config)
        if ram is not None:
            svc["ram"] = ram

        if "enable_network" in config:
            self._set_network_state(
                compose_dir, state, bool(config["enable_network"]),
                service_name,
                undo_legacy=bool(config.get("undo_legacy_network")))
        return dests

    def _set_network_state(self, compose_dir, state, enable_network,
                           service_name, undo_legacy=False):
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

        if undo_legacy:
            # Isolation that Docker-Shell <= 1.3 wrote into the main
            # compose file — only on the user's explicit confirmation
            self._undo_legacy_network(compose_dir, names)
        for name in names:
            if name in state["services"]:
                state["services"][name].pop("network", None)
        # The selected service is isolated by the main compose file:
        # lifting that is an explicit wish for this one service only —
        # other services keep whatever their compose file says.
        if service_name and self._effective_services(compose_dir).get(
                service_name, {}).get("network_mode") == "none":
            state["services"].setdefault(
                service_name, {"folders": {}})["network"] = "default"

    def set_network(self, compose_dir, enable_network, service_name=None,
                    undo_legacy_network=False):
        """Network isolation on/off.

        enable_network=False -> network_mode: "none" via the override
        enable_network=True  -> isolation lifted again
        The main compose file is not edited: the project's own network
        settings (network_mode, networks) come back unchanged when the
        isolation is lifted. (undo_legacy_network: see
        legacy_network_services.)
        """
        with self._transaction(compose_dir):
            self._check_project(compose_dir)
            state = self._load_state(compose_dir)
            self._set_network_state(compose_dir, state, enable_network,
                                    service_name,
                                    undo_legacy=undo_legacy_network)
            self._commit(compose_dir, state)

    def write_override(self, compose_dir, service_name, config):
        """Apply a folder configuration and regenerate the override file.

        config dict contains:
            target_folder    (str)  — target folder on the host
            mount_mode       (str)  — "rw" | "ro" | "masked" | "main_only"
            ram_limit_gb     (int)  — optional: 0 = no limit. Without
                                      both RAM keys the limit stays as it
                                      is (the window sends them only when
                                      the user changed the control).
            ram_limit_bytes  (int)  — optional exact limit (wins over _gb)
            enable_network   (bool) — optional: also switch the isolation
            undo_legacy_network (bool) — optional, with enable_network:
                                      see legacy_network_services
            new_dest         (str)  — optional container path for a folder
                                      that is not mounted yet
            live_dests       (list) — optional container paths of a folder
                                      that is mounted, but only the running
                                      container knows where
            reset_subtree    (bool) — optional: forget the individual
                                      settings of all subfolders ("Unmask")

        Only the target folder is changed — at every container path it is
        mounted at; all other folders and services Docker-Shell manages in
        this project keep their settings.
        """
        with self._transaction(compose_dir):
            self._check_project(compose_dir)
            target = Path(str(config["target_folder"])).resolve()
            mode = config.get("mount_mode", "rw")
            if mode not in MOUNT_MODE_IDS:
                mode = "rw"
            state = self._load_state(compose_dir)
            self._set_folder_state(compose_dir, state, service_name, target,
                                   mode, config)
            self._commit(compose_dir, state)

    # ── Apply ──────────────────────────────────────────────────

    def _services_to_start(self, compose_dir, info):
        """Services to name on `docker compose up`. [] = none, the plain
        call covers the project. A running service that belongs to a
        profile is NOT part of a plain `up`: Compose would leave it alone
        and the change would silently not arrive. Naming it activates its
        profile. (Profiles can be inherited through `extends`, hence the
        resolved services.)"""
        if not info["running"]:
            return []
        services = self._effective_services(compose_dir)
        if not any(conf.get("profiles") for conf in services.values()):
            return []
        out, _, rc = self._run(
            self._compose_cmd(compose_dir, "config", "--services"),
            timeout=30, cwd=str(compose_dir))
        if rc != 0:
            return []
        enabled = out.split()
        extra = [s for s in info["running"]
                 if s not in enabled and s in services]
        return enabled + extra if extra else []

    def _up(self, compose_dir):
        """`docker compose up -d` for the project exactly as the current
        project info describes it. Checks nothing itself: run_and_apply
        looks at the project and keeps that look for check, start and undo.

        Returns (success: bool, error_message: str | None)
        """
        info = self._project_info(compose_dir)
        services = self._services_to_start(compose_dir, info)
        _, err, rc = self._run(
            self._compose_cmd(compose_dir, "up", "-d", *services),
            timeout=120,
            cwd=str(compose_dir),
        )
        if rc == 0:
            return True, None
        return False, tr("docker compose up failed (rc={}):\n{}").format(rc, err)

    def apply_compose(self, compose_dir, project=None, container=None):
        """Bring the project up with the files as they are — under the
        name, env file and profiles it is running with, and only if it is
        a project Docker-Shell can address (see _check_project).

        Returns (success: bool, error_message: str | None)
        """
        try:
            return self.run_and_apply(compose_dir, project=project,
                                      container=container)
        except (ValueError, OSError, RestoreError) as e:
            return False, str(e)

    # ── Persist / remove share (main compose) ──────────────────

    def _target_entries(self, target_folder, target_dest, mount_mode):
        """Volume entries for the target folder in the given mount mode
        (base entry + sub-masks for 'main folder only')."""
        if mount_mode == "masked":
            return [_volume_entry(TEMP_LEER, target_dest, True)]
        if mount_mode not in ("ro", "main_only"):
            return [_volume_entry(target_folder, target_dest)]
        entries = [_volume_entry(target_folder, target_dest, True)]
        if mount_mode == "main_only":
            for name in self._subfolders(target_folder):
                entries.append(_volume_entry(
                    TEMP_LEER, f"{target_dest.rstrip('/')}/{name}", True))
        return entries

    def _main_for_edit(self, compose_dir):
        """(path, parsed document) of the main compose file for editing."""
        path = self._require_compose_file(compose_dir)
        return path, load_compose_yaml(path)

    @staticmethod
    def _child_dict(parent, key):
        """parent[key] as a dict, created if missing or empty."""
        if not isinstance(parent.get(key), dict):
            parent[key] = {}
        return parent[key]

    def persist_to_main(self, compose_dir, service_name, config):
        """"Make permanent": write the target folder's mount config (and
        the RAM limit) into the MAIN compose file, so it survives override
        deletion and a reset — and record the same in the state.

        A permanently hidden folder is replaced by the sacrificial folder
        in the volumes list; its real path is remembered under
        ``x-docker-shell`` so the folder can be shown again later.

        Main file and override are checked together before either is
        replaced."""
        with self._transaction(compose_dir):
            self._check_project(compose_dir)
            target = Path(str(config["target_folder"])).resolve()
            mode = config.get("mount_mode", "rw")
            if mode not in MOUNT_MODE_IDS:
                mode = "rw"
            state = self._load_state(compose_dir)
            dests = self._set_folder_state(compose_dir, state, service_name,
                                           target, mode, config)

            _, compose = self._main_for_edit(compose_dir)
            services = compose.get("services")
            svc = services.get(service_name) if isinstance(services, dict) else None
            if not isinstance(svc, dict):
                raise ValueError(
                    tr("Service '{}' not found in the compose file.").format(service_name))
            # The generated masks below the folder are rewritten with it, so
            # nothing is left there for an earlier "Unmask" to show again
            folders = state["services"][service_name]["folders"]
            for sub in [d for d, info in folders.items()
                        if info["mode"] == LIFT
                        and any(_is_under(d, dest) for dest in dests)]:
                del folders[sub]

            meta = self._child_dict(compose, STATE_KEY)
            hidden = self._child_dict(self._child_dict(meta, "masked"), service_name)
            hidden.pop(str(target), None)
            keep = set()    # folders that were hidden on their own
            for value in hidden.values():
                for dest in value if isinstance(value, list) else [value]:
                    keep.add(_norm_dest(_unesc(dest)))

            def belongs_to_target(raw, resolved):
                """The folder's mount at one of its container paths, or a
                generated mask below one."""
                if resolved is None:
                    return _norm_dest(self._vol_src_dest(raw)[1]) in dests
                kind, src, dest, _ = resolved
                if dest in dests:
                    return True
                return (kind == "bind" and is_mask_source(src)
                        and dest not in keep
                        and any(_is_under(dest, d) for d in dests))

            volumes = [raw for raw, resolved
                       in self._resolve_entries(compose_dir, compose, service_name)
                       if not belongs_to_target(raw, resolved)]
            for dest in dests:
                volumes += self._target_entries(str(target), dest, mode)
            svc["volumes"] = volumes
            if mode == "masked":
                hidden[str(target)] = (_esc(dests[0]) if len(dests) == 1
                                       else [_esc(d) for d in dests])
            if not hidden:
                del meta["masked"][service_name]
            if not meta["masked"]:
                del meta["masked"]
            if not meta:
                del compose[STATE_KEY]

            ram = self._ram_value(config)
            if ram is None:
                # Not touched in this window: the limit that is in force
                # through the override becomes permanent with the folder;
                # without one the main file keeps what it says.
                ram = state["services"][service_name].get("ram")
            limits = ((svc.get("deploy") or {}).get("resources") or {}).get("limits")
            if ram == "off":
                svc.pop("mem_limit", None)
                if isinstance(limits, dict):
                    limits.pop("memory", None)
                if "extends" in svc:
                    # A limit the service inherits is still there without
                    # its own entry. It is switched off HERE, in the main
                    # file — in the override it would come back with the
                    # next reset.
                    with self._candidate(
                            compose_dir, dump_compose_yaml(compose)) as probe:
                        resolved = self._resolved_volumes(compose_dir, probe)
                    left = ((resolved or {}).get("services") or {}).get(
                        service_name) or {}
                    if left.get("mem_limit") is not None:
                        svc["mem_limit"] = RESET
                    if ((((left.get("deploy") or {}).get("resources") or {})
                         .get("limits") or {}).get("memory")) is not None:
                        deploy = self._child_dict(svc, "deploy")
                        resources = self._child_dict(deploy, "resources")
                        self._child_dict(resources, "limits")["memory"] = RESET
            elif ram is not None:
                inherited = self._effective_services(compose_dir).get(
                    service_name) or {}
                inherited_limits = (((inherited.get("deploy") or {})
                                     .get("resources") or {}).get("limits") or {})
                uses_mem_limit = ("mem_limit" in svc
                                  or inherited.get("mem_limit") is not None)
                uses_deploy = ((isinstance(limits, dict) and "memory" in limits)
                               or inherited_limits.get("memory") is not None)
                if uses_mem_limit:
                    # same key as before — a second, different limit under
                    # deploy would be rejected by Compose
                    svc["mem_limit"] = ram
                if uses_deploy or not uses_mem_limit:
                    deploy = self._child_dict(svc, "deploy")
                    resources = self._child_dict(deploy, "resources")
                    self._child_dict(resources, "limits")["memory"] = ram

            self._commit(compose_dir, state, main=compose)
            log.info("Persisted to main compose: %s -> %s", target, mode)

    def parent_mount_of(self, compose_dir, service_name, target_folder,
                        state=None):
        """Container path of a configured mount of a folder ABOVE the
        target folder (main compose file or Docker-Shell state), or None."""
        target = Path(str(target_folder)).resolve()
        if state is None:
            state = self._read_state(compose_dir)
        pairs = [(src, dest)
                 for src, dest in self._compose_volumes(compose_dir, service_name)
                 if not is_mask_source(src)]
        pairs += self._main_mapping(compose_dir, service_name)
        folders = (state["services"].get(service_name) or {}).get("folders") or {}
        pairs += [(info["host"], dest) for dest, info in folders.items()
                  if info.get("host") and info["mode"] != LIFT]
        parents = [(Path(str(src)), _norm_dest(dest)) for src, dest in pairs
                   if src and Path(str(src)) in target.parents]
        if not parents:
            return None
        return max(parents, key=lambda p: len(p[0].parts))[1]

    def _verify_removed(self, model, service_name, target):
        """Stop "Remove share" if the resulting configuration still mounts
        the folder (or a part of it) into the container."""
        if not model:
            return
        svc = (model.get("services") or {}).get(service_name) or {}
        left = []
        for vol in svc.get("volumes") or []:
            entry = self._model_entry(vol)
            if not entry or entry[0] != "bind" or is_mask_source(entry[1]):
                continue
            src = Path(entry[1])
            if src == target or target in src.parents:
                left.append(f"{entry[1]} -> {entry[2]}")
        if left:
            raise ValueError(tr(
                "The share cannot be removed completely — the container "
                "would still reach the folder through:\n{}\n\nNothing was "
                "changed. The entry is probably defined in a place "
                "Docker-Shell cannot edit (extends, include).").format(
                    "\n".join(left)))

    def remove_share(self, compose_dir, service_name, target_folder,
                     apply=True, project=None, container=None):
        """Remove the target folder's mounts (and everything Docker-Shell
        set up below them) from BOTH the main compose file and the
        override, then apply (apply=False: the caller applies).

        A folder that is only reachable through the mount of a parent
        folder has no share of its own — removing "it" would not take any
        access away, so that is refused (ValueError). The same error is
        raised if the configuration Compose resolves afterwards would
        still mount the folder.

        Returns (success: bool, error_message: str | None)
        """
        if apply:
            return self.run_and_apply(
                compose_dir,
                lambda: self.remove_share(compose_dir, service_name,
                                          target_folder, apply=False),
                project=project, container=container)

        with self._transaction(compose_dir):
            self._check_project(compose_dir)
            target = Path(str(target_folder)).resolve()
            state = self._load_state(compose_dir)
            parent = self.parent_mount_of(compose_dir, service_name, target,
                                          state)
            if parent:
                raise ValueError(tr(
                    "This folder is part of the mount of its parent folder "
                    "({}), so it has no share of its own to remove.\n\nUse "
                    "\"Hidden (masked)\" to hide it, or remove the share of the "
                    "parent folder.").format(parent))
            dests = self._target_dests(compose_dir, service_name, state,
                                       target, {})

            def concerns_target(dest):
                return any(dest == d or _is_under(dest, d) for d in dests)

            def is_part_of_target(host):
                host = Path(str(host))
                return host == target or target in host.parents

            def is_share_of_target(raw, resolved):
                """The folder's own mounts, mounts of its subfolders, and
                masks at or below its container paths."""
                if resolved is None:
                    return _norm_dest(self._vol_src_dest(raw)[1]) in dests
                kind, src, dest, _ = resolved
                if kind != "bind":
                    return False
                if is_mask_source(src):
                    return concerns_target(dest)
                return is_part_of_target(src)

            # Main compose
            _, compose = self._main_for_edit(compose_dir)
            services = compose.get("services")
            svc = services.get(service_name) if isinstance(services, dict) else None
            changed = False
            if isinstance(svc, dict) and svc.get("volumes"):
                kept = [raw for raw, resolved
                        in self._resolve_entries(compose_dir, compose, service_name)
                        if not is_share_of_target(raw, resolved)]
                if len(kept) != len(svc["volumes"]):
                    svc["volumes"] = kept
                    changed = True
            meta = compose.get(STATE_KEY)
            masked = meta.get("masked") if isinstance(meta, dict) else None
            hidden = masked.get(service_name) if isinstance(masked, dict) else None
            if isinstance(hidden, dict):
                for host in [h for h in hidden if is_part_of_target(h)]:
                    del hidden[host]
                    changed = True
                if not hidden:
                    del masked[service_name]
                if not masked:
                    del meta["masked"]
                if not meta:
                    del compose[STATE_KEY]

            # Docker-Shell state (override)
            svc_state = state["services"].get(service_name)
            if svc_state:
                for dest in [d for d in svc_state.get("folders") or {}
                             if concerns_target(d)]:
                    del svc_state["folders"][dest]

            self._commit(
                compose_dir, state, main=compose if changed else None,
                verify=lambda model: self._verify_removed(
                    model, service_name, target))
            log.info("Share removed: %s", target)
        return True, None

    # ── Network isolation written by Docker-Shell <= 1.3 ───────

    @staticmethod
    def _strip_legacy_network(main, original, scope=None):
        """Take `network_mode: none` out of `main` wherever `original` (the
        backup) did not have it. Returns the names of the changed services."""
        main_services = main.get("services") if isinstance(main, dict) else None
        orig_services = (original.get("services")
                         if isinstance(original, dict) else None)
        if not isinstance(main_services, dict) or not isinstance(orig_services, dict):
            return []
        changed = []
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
                changed.append(str(name))
        return changed

    def legacy_network_services(self, compose_dir):
        """Services whose `network_mode: none` in the main compose file MAY
        come from Docker-Shell <= 1.3 (which wrote the isolation there):
        a backup made by such a version exists and does not have the entry.

        That is a hint, not proof — the user may have added the line
        later. The entry is therefore only ever removed after asking
        (undo_legacy_network=True on reset_compose / set_network /
        write_override)."""
        path = find_compose_file(compose_dir)
        backup = Path(compose_dir) / LEGACY_BACKUP_NAME
        if not path or not backup.is_file():
            return []
        try:
            return self._strip_legacy_network(load_compose_yaml(path),
                                              load_compose_yaml(backup))
        except (OSError, yaml.YAMLError):
            return []

    def _undo_legacy_network(self, compose_dir, scope=None):
        """Take the isolation written by Docker-Shell <= 1.3 out of the
        main compose file again (see legacy_network_services); entries the
        backup already had are the user's and stay.

        If that was the only thing the old version changed, the untouched
        original is put back instead (comments, layout and exact values
        included) and the backup has done its job."""
        path = find_compose_file(compose_dir)
        backup = Path(compose_dir) / LEGACY_BACKUP_NAME
        if not path or not backup.is_file():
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

        with self._transaction(compose_dir):
            if restore_original:
                shutil.copy2(backup, path)
                backup.unlink()
                log.info("Main compose restored from its backup: %s", path)
            else:
                _write_atomic(path, dump_compose_yaml(main))
                log.info("Legacy network isolation removed from %s", path)
            self._volume_cache.clear()
        return True

    # ── Reset ──────────────────────────────────────────────────

    def reset_compose(self, compose_dir, undo_legacy_network=False,
                      remove_unclear_override=False, project=None,
                      container=None):
        """Reset: remove Docker-Shell's override file (and with it every
        non-permanent setting) and give back an override file of the user
        that was set aside.

        Changes made with "Make permanent" / "Remove share" are part of the
        main compose file and stay. The main compose file is not touched —
        unless the caller asked the user and passes
        undo_legacy_network=True (see legacy_network_services).

        An override file that only LOOKS like Docker-Shell's is left alone
        unless remove_unclear_override=True (the user confirmed it).

        Returns (success: bool, error_message: str | None)
        """
        def change():
            base = find_compose_file(compose_dir)
            if not base:
                return
            overrides = find_override_files(compose_dir)
            slot = overrides[0] if overrides else override_path_for(base)
            if overrides:
                try:
                    kind = self._classify_override(load_compose_yaml(slot), slot)
                except (OSError, yaml.YAMLError):
                    kind = "foreign"
                if kind in ("current", "legacy") or (
                        kind == "unclear" and remove_unclear_override):
                    slot.unlink()
                    log.info("Override deleted: %s", slot)
            user_override = self.override_backup_path(compose_dir)
            if user_override.exists() and not slot.exists():
                os.replace(str(user_override), str(slot))
                log.info("Original override restored: %s", slot)
            if undo_legacy_network:
                self._undo_legacy_network(compose_dir)
            self._volume_cache.clear()

        try:
            return self.run_and_apply(compose_dir, change, project=project,
                                      container=container)
        except StaleViewError:
            raise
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
        self._asked_writable = set()       # projects already asked about old masks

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
        self.after(150, lambda: self._check_health(container))

    def _check_health(self, container):
        """Things in the project that need the user's attention before
        the next change (asked once when the panel opens)."""
        self._check_orphaned_masks(container)
        self._check_writable_masks(self.selected_container or container)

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
        self._run_action(
            lambda: self.backend.remove_orphaned_masks(compose_dir,
                                                       service_name),
            "{}")

    def _check_writable_masks(self, container):
        """Masks created by Docker-Shell <= 1.3 are writable: a container
        can write into the shared sacrificial folder. Offer to fix that."""
        compose_dir = container.get("compose_dir")
        if not compose_dir or compose_dir in self._asked_writable:
            return
        self._asked_writable.add(compose_dir)
        try:
            found = self.backend.find_writable_masks(compose_dir)
        except Exception:
            log.exception("Mask check failed")
            return
        if not found:
            return
        listing = "\n".join(
            f"• {service}: {dest}"
            for service, dests in sorted(found.items()) for dest in dests)
        if not messagebox.askyesno(
                tr("Writable masks"),
                tr("These hidden folders are masked with a WRITABLE mount "
                   "(created by an older Docker-Shell version):\n\n{}\n\n"
                   "A container can write into such a mask, and whatever it "
                   "writes shows up in every other hidden folder.\n\nMake "
                   "them read-only now? The containers are restarted."
                   ).format(listing),
                parent=self):
            return
        self._run_action(lambda: self.backend.harden_masks(compose_dir), "{}")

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

    def _project(self):
        """Compose project of the container this panel shows. Every change
        is made for THAT project: if another one runs from the folder by
        the time a button is pressed, the backend refuses."""
        return (self.selected_container or {}).get("project")

    def _find_container(self, service_name, compose_dir):
        """Re-resolve a container after compose up (new ID after recreate)
        — same folder, same service, same project."""
        project = self._project()
        for ctr in self.backend.scan_containers(str(self.target_folder)):
            if (not ctr.get("warning")
                    and ctr.get("service_name") == service_name
                    and ctr.get("compose_dir") == compose_dir
                    and (not project or ctr.get("project") == project)):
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
            exact_bytes=mem_bytes if has_ram and (
                mem_bytes % GIB or mem_bytes > 64 * GIB) else None)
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
            if status.get("mount_points", 1) > 1:
                # Mounted at several container paths: the most permissive
                # one is shown, and every action covers all of them
                notes.append(tr("{} mount points").format(
                    status["mount_points"]))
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
        config = {
            "target_folder": str(self.target_folder),
            "mount_mode": mount_mode or self._selected_mount_mode(),
        }
        # RAM and network belong to the whole service, and this window
        # only knows what they were when it opened. They are sent only if
        # the user changed them here — otherwise an old window would put
        # back what another window (or another folder's OK) has set since.
        ram_on = bool(self.toggle_ram.get())
        ram_bytes = (self._ram_exact or self._ram_gb * GIB) if ram_on else 0
        if ram_bytes != (status.get("memory_bytes") or 0):
            config["ram_limit_gb"] = self._ram_gb if ram_on else 0
            config["ram_limit_bytes"] = self._ram_exact if ram_on else None
        # Re-applying an untouched network switch would also reach every
        # service of the project (scope "all") and undo isolation that was
        # set for one of them on purpose.
        enable_network = bool(self.toggle_network.get())
        if enable_network == bool(status.get("is_isolated")):
            config["enable_network"] = enable_network
        # Mounted, but neither the compose file nor our own state says
        # where: keep the container paths the folder has right now
        if status.get("live_dests"):
            config["live_dests"] = list(status["live_dests"])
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

    def _run_guarded(self, compose_dir, change):
        """Run a change through the backend and bring the project up — all
        or nothing, see DockerBackend.run_and_apply. If the project has an
        override file that is not (or not surely) Docker-Shell's, ask what
        to do with it first.

        Returns (success, error message) or None if the user declined."""
        override = None
        while True:
            try:
                return self.backend.run_and_apply(
                    compose_dir, change, override=override,
                    project=self._project(),
                    container=(self.selected_container or {}).get("id"))
            except UnclearOverrideError as e:
                if override:
                    raise
                answer = messagebox.askyesnocancel(
                    APP_TITLE,
                    tr("This project has an override file that looks like "
                       "one written by an older Docker-Shell version — but "
                       "that cannot be told for sure:\n{}\n\nYes: it is "
                       "Docker-Shell's, take it over.\nNo: it is mine — "
                       "move it to\n{}\nuntil \"Reset project\" puts it "
                       "back.").format(
                        e.path, self.backend.override_backup_path(compose_dir)),
                    parent=self)
                if answer is None:
                    return None
                override = "claim" if answer else "adopt"
            except ForeignOverrideError as e:
                if override:
                    raise
                if not messagebox.askyesno(
                        APP_TITLE,
                        tr("This project already has an override file that "
                           "Docker-Shell did not create:\n{}\n\nDocker-Shell "
                           "needs an override file of its own. Move yours to\n{}\n"
                           "and continue? Its settings stop applying until "
                           "\"Reset project\" puts it back.").format(
                            e.path,
                            self.backend.override_backup_path(compose_dir)),
                        parent=self):
                    return None
                override = "adopt"

    def _ask_legacy_network(self, compose_dir):
        """Docker-Shell <= 1.3 wrote network isolation into the main compose
        file. Whether a `network_mode: none` there is such a leftover or the
        user's own setting cannot be told for sure — so ask. Returns True
        if the entries shall be removed."""
        try:
            services = self.backend.legacy_network_services(compose_dir)
        except Exception:
            log.exception("Legacy network check failed")
            return False
        if not services:
            return False
        return bool(messagebox.askyesno(
            APP_TITLE,
            tr("The main compose file sets network_mode: none for: {}\n\n"
               "A backup made by an older Docker-Shell version does not "
               "contain that. If that version switched the network off for "
               "you, the entry can be removed from the main compose file "
               "now.\n\nRemove it? Choose No if you added it yourself."
               ).format(", ".join(services)),
            parent=self))

    def _run_action(self, change, failed_text, reload=True, config=None):
        """Common frame of the action buttons: run the change, show errors,
        refresh the panel. Returns True on success."""
        container = self.selected_container
        compose_dir = container["compose_dir"]
        try:
            if config is not None and config.get("enable_network") \
                    and self._ask_legacy_network(compose_dir):
                config["undo_legacy_network"] = True
            result = self._run_guarded(compose_dir, change)
            if result is None:
                return False
            success, err = result
            if not success:
                # the containers may have been recreated on the way
                self._refresh_container(container, compose_dir)
                messagebox.showerror(tr("Error"), err, parent=self)
                return False
            if reload:
                # compose up recreated the container, the old ID is stale ->
                # re-resolve and refresh the panel
                self._reload_after_apply(container, compose_dir)
            return True
        except StaleViewError as e:
            self._view_was_stale(container, compose_dir, e)
            return False
        except Exception as e:
            log.exception("Action failed")
            messagebox.showerror(
                tr("Error"), failed_text.format(e), parent=self)
            return False

    def _refresh_container(self, container, compose_dir):
        """Show the service's current container (if there is one)."""
        try:
            fresh = self._find_container(container.get("service_name"),
                                         compose_dir)
        except Exception:
            log.exception("Container lookup failed")
            return
        if fresh:
            self.selected_container = fresh
            self._load_status(fresh)

    def _view_was_stale(self, container, compose_dir, error):
        """The backend refused because this panel showed a container that
        no longer exists: show the current one, then say so."""
        self._refresh_container(container, compose_dir)
        messagebox.showwarning(APP_TITLE, str(error), parent=self)

    def _confirm_result(self, compose_dir, service_name, requested):
        """The files are written and the project is up — but what counts
        is what the container can do with the folder now. Look, and say so
        if that is not what was asked for (requested: a mount mode, or None
        for "not mounted") — or if it cannot be told. Returns True only
        if the container shows the folder as requested."""
        container = status = None
        try:
            container = self._find_container(service_name, compose_dir)
            if container:
                status = self.backend.get_status(
                    container["id"], self.target_folder,
                    compose_dir=compose_dir, service_name=service_name)
        except Exception:
            log.exception("Result check failed")
        if not status:
            # Not found (it may have stopped right after the start) or not
            # readable: unknown is not the same as fine
            self.lbl_status.configure(
                text=tr("Applied — but the container could not be read "
                        "afterwards. Use 'Back' to reload the status."),
                text_color="#e0a030")
            messagebox.showwarning(
                APP_TITLE,
                tr("The change was applied, but the container could not be "
                   "read afterwards (it may have stopped right after the "
                   "start).\n\nWhether it treats this folder as requested "
                   "is unknown. Use 'Back' to reload the list and check "
                   "the status."),
                parent=self)
            return False
        if status["mount_mode"] == requested:
            return True
        self.selected_container = container
        self._load_status(container)

        def name(mode):
            return tr(MODE_LABELS[mode]) if mode else tr("Not mounted")

        messagebox.showwarning(
            APP_TITLE,
            tr("The change was applied, but the container does not treat "
               "this folder as requested.\n\nRequested: {}\nIn the "
               "container: {}\n\nA folder above it, or a mount Docker-Shell "
               "does not manage, decides here.").format(
                name(requested), name(status["mount_mode"])),
            parent=self)
        return False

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

        if self._run_action(
                lambda: self.backend.write_override(
                    compose_dir, service_name, config),
                tr("Apply failed:\n{}"), reload=False, config=config):
            # Success -> close silently (Q&A3 F10) — if the container
            # really shows the folder the way it was asked for
            if self._confirm_result(compose_dir, service_name,
                                    config["mount_mode"]):
                self.quit()

    # ── Action: unmask ─────────────────────────────────────────

    def _on_demask(self):
        """Lift all masks -> everything back to read-only (Q&A3 F3)."""
        container = self.selected_container
        if not container or not self.current_status:
            return

        compose_dir = container["compose_dir"]
        service_name = container.get("service_name", container["name"])

        config = self._collect_config("ro")   # unmask -> everything RO
        config["reset_subtree"] = True        # incl. hidden subfolders

        if self._run_action(
                lambda: self.backend.write_override(
                    compose_dir, service_name, config),
                tr("Unmask failed:\n{}"), config=config):
            self._confirm_result(compose_dir, service_name, "ro")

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

        if self._run_action(
                lambda: self.backend.persist_to_main(
                    compose_dir, service_name, config),
                tr("Make permanent failed:\n{}"), config=config):
            self._confirm_result(compose_dir, service_name,
                                 config["mount_mode"])
            self.lbl_status.configure(
                text=self.lbl_status.cget("text") + "\n✔ "
                + tr("Saved to the main compose file — survives a reset now."),
            )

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

        if self._run_action(
                lambda: self.backend.remove_share(
                    compose_dir, service_name, str(self.target_folder),
                    apply=False),
                tr("Remove share failed:\n{}")):
            self._confirm_result(compose_dir, service_name, None)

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
            # An override that only LOOKS like ours is not deleted unasked
            remove_unclear = False
            kind, ov_path = self.backend.override_kind(compose_dir)
            if kind == "unclear":
                answer = messagebox.askyesnocancel(
                    tr("Reset project"),
                    tr("The override file of this project looks like one "
                       "written by an older Docker-Shell version — but that "
                       "cannot be told for sure:\n{}\n\nYes: it is "
                       "Docker-Shell's, remove it.\nNo: it is mine, keep "
                       "it.").format(ov_path),
                    parent=self)
                if answer is None:
                    return
                remove_unclear = answer
            undo_network = self._ask_legacy_network(compose_dir)

            success, err = self.backend.reset_compose(
                compose_dir, undo_legacy_network=undo_network,
                remove_unclear_override=remove_unclear,
                project=container.get("project"),
                container=container.get("id"))
            if not success:
                self._refresh_container(container, compose_dir)
                messagebox.showerror(tr("Error"), err, parent=self)
                return
            self._reload_after_apply(container, compose_dir)
        except StaleViewError as e:
            self._view_was_stale(container, compose_dir, e)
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
