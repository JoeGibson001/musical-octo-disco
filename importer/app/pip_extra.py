"""Install EXTRA_PIP_PACKAGES (yt-dlp plugins from PyPI) when the container starts.

Run by docker-entrypoint.sh as root, before the importer drops to PUID:PGID:

    python -m app.pip_extra

pip runs in this process with the network guard installed, so it follows the same
rules as everything else: through PROXY_URL when set, DNS over HTTPS only. The
result is written to /data/pip-extra.json for the admin screen. A failed install
is reported there but never stops the importer from starting.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
from pathlib import Path
from typing import TextIO

from app.config import Settings
from app.db import utcnow
from app.services import netguard
from app.services.plugins import PIP_STATUS_FILE

_SPEC = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\],<>=!~]*$")


def packages(raw: str) -> list[str]:
    """Package specs from EXTRA_PIP_PACKAGES (spaces or commas between them).

    Only plain requirement specs (name, extras, version) are allowed: no pip options,
    URLs or file paths.
    """
    specs = [s for s in re.split(r"[\s,]+(?![^\[]*\])", raw.strip()) if s]
    for spec in specs:
        if not _SPEC.match(spec):
            raise ValueError(f"Not a plain package name: {spec!r}")
    return specs


class _Tee(io.TextIOBase):
    """Writes to the container log and keeps a copy for the admin screen."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.copy = io.StringIO()

    def write(self, text: str) -> int:
        self.stream.write(text)
        return self.copy.write(text)

    def flush(self) -> None:
        self.stream.flush()


def main() -> int:
    settings = Settings.from_env()
    status_file = settings.data_dir / PIP_STATUS_FILE
    status: dict[str, object] = {"packages": [], "ok": False, "finished_at": None, "output": ""}
    try:
        specs = packages(settings.extra_pip_packages)
    except ValueError as exc:
        status["output"] = f"EXTRA_PIP_PACKAGES: {exc}"
        _write(status_file, status)
        print(status["output"], file=sys.stderr)
        return 0
    if not specs:
        status_file.unlink(missing_ok=True)
        return 0
    status["packages"] = specs

    netguard.install(settings.proxy_url, settings.doh_urls)
    from pip._internal.cli.main import main as pip_main

    tee = _Tee(sys.stdout)
    print(f"EXTRA_PIP_PACKAGES: installing {' '.join(specs)}", flush=True)
    try:
        with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(tee):
            code = pip_main(
                ["install", "--no-input", "--root-user-action=ignore", "--progress-bar=off", *specs]
            )
    except SystemExit as exc:  # pip may exit instead of returning
        code = exc.code if isinstance(exc.code, int) else 1
    except Exception as exc:
        tee.write(f"{type(exc).__name__}: {exc}\n")
        code = 1
    status.update(ok=code == 0, exit_code=code, output=tee.copy.getvalue()[-4000:])
    status["finished_at"] = utcnow().isoformat()
    _write(status_file, status)
    if code != 0:
        print("EXTRA_PIP_PACKAGES: install failed; starting anyway.", file=sys.stderr)
    return 0


def _write(path: Path, status: dict[str, object]) -> None:
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(status, indent=2), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
