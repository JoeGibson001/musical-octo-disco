"""yt-dlp plugins: the plugin folder, loading, upload and removal (CLAUDE.md section 11).

Plugins live in /data/yt-dlp-plugins, one per folder (or zip), in yt-dlp's layout:

    yt-dlp-plugins/<plugin>/yt_dlp_plugins/extractor/*.py       (new sites; classes end in IE)
    yt-dlp-plugins/<plugin>/yt_dlp_plugins/postprocessor/*.py   (after-download steps; end in PP)

Plugins installed from PyPI (EXTRA_PIP_PACKAGES, see app/pip_extra.py) are found on
the Python path. yt-dlp loads plugins once per process, so after a change the
importer restarts itself once it isn't busy, and Docker starts it again.
"""

from __future__ import annotations

import importlib
import inspect
import io
import json
import logging
import re
import shutil
import stat
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from app.config import Settings
from app.db import utcnow

log = logging.getLogger(__name__)

PACKAGE = "yt_dlp_plugins"
MAX_ZIP_BYTES = 20 * 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_FILES = 2000
_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
PIP_STATUS_FILE = "pip-extra.json"


class PluginError(ValueError):
    """A plugin problem whose message is safe to show."""


class PluginNotFoundError(LookupError):
    pass


@dataclass
class LoadedClass:
    name: str
    kind: str  # "extractor" or "postprocessor"
    plugin: str  # the plugin folder it came from, or "PyPI"
    file: str
    # Override plugins (class X(BuiltInIE, plugin_name=...)) replace a built-in extractor
    # rather than adding one: the built-in's IE_NAME, and whether yt-dlp actually uses it.
    replaces: str = ""
    active: bool = True


@dataclass
class LoadReport:
    loaded_at: datetime | None = None
    classes: list[LoadedClass] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass
class InstalledPlugin:
    name: str
    kind: str  # "folder" or "zip"
    valid: bool  # has a yt_dlp_plugins package, so yt-dlp will look at it
    files: list[str]
    modified_at: datetime
    classes: list[LoadedClass] = field(default_factory=list)


# --- loading -------------------------------------------------------------------------------


def load(settings: Settings) -> LoadReport:
    """Point yt-dlp at the plugin folder (and the Python path) and load every plugin.

    Errors (a plugin that won't import) are collected and logged, never raised.
    """
    import yt_dlp  # noqa: F401  (registers the extractor and postprocessor plugin types)
    from yt_dlp import globals as ytg
    from yt_dlp import plugins as ytp
    from yt_dlp.extractor import import_extractors

    ytg.plugin_dirs.value = [str(settings.plugin_dir), "default"]
    importlib.invalidate_caches()
    # Overrides register themselves as their module is imported; start a fresh list so the
    # report only shows what this load found.
    ytg.plugin_ies_overrides.value.clear()
    messages: list[str] = []
    original = ytp.write_string
    ytp.write_string = lambda text, *args, **kwargs: messages.append(str(text))
    try:
        ytp.load_all_plugins()
    finally:
        ytp.write_string = original
    # Build yt-dlp's extractor list now, after the plugins, so overrides are in it.
    import_extractors()

    report = LoadReport(loaded_at=utcnow())
    for kind, classes in (
        ("extractor", ytg.plugin_ies.value),
        ("postprocessor", ytg.plugin_pps.value),
    ):
        for name, cls in sorted(classes.items()):
            file = _file_of(cls)
            report.classes.append(LoadedClass(name, kind, _plugin_of(settings, file), file))
    report.classes.extend(_overrides(settings, report.errors))
    for message in messages:
        lines = [line for line in message.strip().splitlines() if line.strip()]
        if not lines:
            continue
        summary = lines[0] if len(lines) == 1 else f"{lines[0]}: {lines[-1].strip()}"
        report.errors.append(summary[:500])
        log.error("yt-dlp plugin problem: %s", summary)
    names = ", ".join(c.name for c in report.classes) or "none"
    log.info("yt-dlp plugins loaded: %s", names)
    return report


def _overrides(settings: Settings, errors: list[str]) -> list[LoadedClass]:
    """Override plugins, and whether yt-dlp matches links with them.

    yt-dlp picks the extractor for a link from its extractor list. An override only
    takes part if that list holds it: not when lazy extractors are on (the list holds
    stubs with the built-in's URL pattern) or when the list was built before the
    plugin loaded.
    """
    from yt_dlp import globals as ytg

    registry = ytg.extractors.value
    found = []
    for base, overrides in ytg.plugin_ies_overrides.value.items():
        replaces = str(getattr(base, "IE_NAME", "") or base.__name__.removesuffix("IE"))
        current = registry.get(base.__name__)
        for cls in overrides:
            active = isinstance(current, type) and issubclass(current, cls)
            file = _file_of(cls)
            found.append(
                LoadedClass(
                    cls.__name__,
                    "extractor",
                    _plugin_of(settings, file),
                    file,
                    replaces=replaces,
                    active=active,
                )
            )
            if not active:
                why = (
                    "lazy extractors are on (set YTDLP_NO_LAZY_EXTRACTORS=1)"
                    if ytg.LAZY_EXTRACTORS.value
                    else "yt-dlp's extractor list was built before it loaded"
                )
                errors.append(
                    f"{cls.__name__} replaces {replaces}, but yt-dlp won't use it for links: {why}."
                )
    return found


def _file_of(cls: type) -> str:
    try:
        return inspect.getfile(cls)
    except (TypeError, OSError):
        return ""


def _plugin_of(settings: Settings, file: str) -> str:
    if not file:
        return "unknown"
    try:
        relative = Path(file).resolve().relative_to(settings.plugin_dir.resolve())
    except ValueError:
        return "PyPI"
    return relative.parts[0]


# --- the folder --------------------------------------------------------------------------------


def installed(settings: Settings, report: LoadReport | None = None) -> list[InstalledPlugin]:
    """What's in the plugin folder (hidden files skipped), with what each one loaded."""
    folder = settings.plugin_dir
    if not folder.is_dir():
        return []
    result = []
    for child in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if child.name.startswith("."):
            continue
        if child.is_dir():
            package = child / PACKAGE
            files = sorted(
                p.relative_to(child).as_posix() for p in package.rglob("*.py") if p.is_file()
            )
            kind, valid = "folder", package.is_dir()
        elif child.is_file() and child.suffix.lower() == ".zip":
            try:
                with zipfile.ZipFile(child) as archive:
                    names = archive.namelist()
            except (zipfile.BadZipFile, OSError):
                names = []
            files = sorted(n for n in names if n.startswith(f"{PACKAGE}/") and n.endswith(".py"))
            kind, valid = "zip", bool(files)
        else:
            continue
        modified = datetime.fromtimestamp(child.stat().st_mtime, tz=utcnow().tzinfo)
        classes = [c for c in (report.classes if report else []) if c.plugin == child.name]
        result.append(InstalledPlugin(child.name, kind, valid, files, modified, classes))
    return result


def plugin_name(filename: str) -> str:
    """A safe folder name from an uploaded file's name."""
    base = PurePosixPath(filename.replace("\\", "/")).name
    if base.lower().endswith(".zip"):
        base = base[:-4]
    name = re.sub(r"[^a-z0-9_.-]+", "-", base.lower()).strip("-.")[:64]
    if not _NAME.match(name):
        raise PluginError("Give the plugin zip a name made of letters, numbers, dots or dashes.")
    return name


def install_zip(settings: Settings, filename: str, data: bytes) -> str:
    """Unpack an uploaded plugin zip into its own folder (replacing one of the same name).

    Accepts yt_dlp_plugins/ at the top of the zip, or inside a single top folder
    (as in GitHub's "Download ZIP"). Returns the plugin's folder name.
    """
    name = plugin_name(filename)
    if len(data) > MAX_ZIP_BYTES:
        raise PluginError(f"Plugin zips can be at most {MAX_ZIP_BYTES // (1024 * 1024)} MB.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PluginError("That isn't a zip file.") from None
    with archive:
        entries = [info for info in archive.infolist() if not info.is_dir()]
        if len(entries) > MAX_FILES:
            raise PluginError(f"The zip has more than {MAX_FILES} files.")
        for info in entries:
            _check_entry(info)
        if sum(info.file_size for info in entries) > MAX_UNPACKED_BYTES:
            raise PluginError("The zip unpacks to more than 100 MB.")
        prefix = _package_prefix([info.filename for info in entries])
        wanted = [
            (info, info.filename[len(prefix) :])
            for info in entries
            if info.filename.startswith(prefix)
        ]
        if not any(rel.startswith(f"{PACKAGE}/") and rel.endswith(".py") for _, rel in wanted):
            raise PluginError(f"The zip's {PACKAGE} folder has no Python files.")

        folder = settings.plugin_dir
        folder.mkdir(parents=True, exist_ok=True)
        staging = folder / f".incoming-{name}"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            budget = MAX_UNPACKED_BYTES
            for info, rel in wanted:
                target = staging / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as out:
                    while chunk := source.read(64 * 1024):
                        budget -= len(chunk)
                        if budget < 0:  # the sizes in a zip's directory can lie
                            raise PluginError("The zip unpacks to more than 100 MB.")
                        out.write(chunk)
            final = folder / name
            if final.is_dir():
                shutil.rmtree(final)
            elif final.exists():
                final.unlink()
            staging.rename(final)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    log.info("Installed yt-dlp plugin %s (%d files)", name, len(wanted))
    return name


def _check_entry(info: zipfile.ZipInfo) -> None:
    name = info.filename
    parts = name.split("/")
    if (
        name.startswith("/")
        or "\\" in name
        or ":" in parts[0]
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise PluginError(f"The zip has an unsafe path: {name[:200]}")
    if stat.S_ISLNK(info.external_attr >> 16):
        raise PluginError(f"The zip has a symbolic link, which isn't allowed: {name[:200]}")


def _package_prefix(names: list[str]) -> str:
    if any(n.startswith(f"{PACKAGE}/") for n in names):
        return ""
    tops = {n.split("/", 1)[0] for n in names}
    if len(tops) == 1 and all("/" in n for n in names):
        top = tops.pop()
        if any(n.startswith(f"{top}/{PACKAGE}/") for n in names):
            return f"{top}/"
    raise PluginError(
        f"The zip needs a {PACKAGE} folder at the top (yt-dlp's plugin layout), "
        f"e.g. {PACKAGE}/extractor/mysite.py."
    )


def remove(settings: Settings, name: str) -> None:
    """Delete a plugin folder or zip by its exact name in the folder."""
    names = {p.name for p in installed(settings)}
    if name not in names:
        raise PluginNotFoundError
    path = settings.plugin_dir / name
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
    log.info("Removed yt-dlp plugin %s", name)


# --- PyPI ----------------------------------------------------------------------------------------


def pip_status(settings: Settings) -> dict[str, Any] | None:
    """The result of the last EXTRA_PIP_PACKAGES install (written by app/pip_extra.py)."""
    path = settings.data_dir / PIP_STATUS_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
