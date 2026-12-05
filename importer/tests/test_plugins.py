"""yt-dlp plugins: loading from the folder, safe zip uploads, removal, restarts, PyPI specs."""

from __future__ import annotations

import io
import json
import stat
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.pip_extra import packages
from app.services import jobs, plugins

SAMPLE = """\
from yt_dlp.extractor.common import InfoExtractor


class TastebudSampleIE(InfoExtractor):
    _VALID_URL = r"https?://sample\\.invalid/(?P<id>\\w+)"

    def _real_extract(self, url):
        return {"id": self._match_id(url), "title": "x", "url": "http://x.invalid"}
"""


def make_zip(files: dict[str, str], symlink: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def _restore_ytdlp() -> Iterator[None]:
    yield
    from yt_dlp import globals as ytg

    ytg.plugin_dirs.value = ["default"]


# --- uploads --------------------------------------------------------------------------------


def test_install_and_load_a_plugin(settings: Settings) -> None:
    data = make_zip({"yt_dlp_plugins/extractor/tastebud_sample.py": SAMPLE, "README.md": "hi"})
    name = plugins.install_zip(settings, "Tastebud Sample.zip", data)
    assert name == "tastebud-sample"
    folder = settings.plugin_dir / name
    assert (folder / "yt_dlp_plugins/extractor/tastebud_sample.py").is_file()
    assert (folder / "README.md").is_file()

    report = plugins.load(settings)
    loaded = {c.name: c for c in report.classes}
    assert loaded["TastebudSampleIE"].plugin == name
    assert loaded["TastebudSampleIE"].kind == "extractor"
    [listed] = plugins.installed(settings, report)
    assert (listed.name, listed.kind, listed.valid) == (name, "folder", True)
    assert listed.files == ["yt_dlp_plugins/extractor/tastebud_sample.py"]
    assert [c.name for c in listed.classes] == ["TastebudSampleIE"]

    import yt_dlp

    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        assert ydl.get_info_extractor("TastebudSample").suitable("https://sample.invalid/abc")


def test_github_style_zip_with_a_top_folder(settings: Settings) -> None:
    data = make_zip({"my-plugin-main/yt_dlp_plugins/extractor/x.py": "", "my-plugin-main/x.md": ""})
    name = plugins.install_zip(settings, "my-plugin-main.zip", data)
    assert (settings.plugin_dir / name / "yt_dlp_plugins/extractor/x.py").is_file()
    assert (settings.plugin_dir / name / "x.md").is_file()


def test_upload_replaces_a_plugin_of_the_same_name(settings: Settings) -> None:
    plugins.install_zip(settings, "p.zip", make_zip({"yt_dlp_plugins/extractor/old.py": ""}))
    plugins.install_zip(settings, "p.zip", make_zip({"yt_dlp_plugins/extractor/new.py": ""}))
    [listed] = plugins.installed(settings)
    assert listed.files == ["yt_dlp_plugins/extractor/new.py"]
    assert not any(p.name.startswith(".") for p in settings.plugin_dir.iterdir())


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not a zip", "isn't a zip"),
        (make_zip({"extractor/x.py": ""}), "needs a yt_dlp_plugins folder"),
        (make_zip({"yt_dlp_plugins/README": ""}), "no Python files"),
        (make_zip({"../yt_dlp_plugins/extractor/x.py": ""}), "unsafe path"),
        (make_zip({"/yt_dlp_plugins/extractor/x.py": ""}), "unsafe path"),
        (make_zip({"yt_dlp_plugins/extractor/x.py": ""}, symlink="yt_dlp_plugins/l"), "symbolic"),
    ],
)
def test_bad_zips_are_refused(settings: Settings, data: bytes, message: str) -> None:
    with pytest.raises(plugins.PluginError, match=message):
        plugins.install_zip(settings, "bad.zip", data)
    assert not settings.plugin_dir.exists() or not any(settings.plugin_dir.iterdir())


def test_zip_bombs_are_refused(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugins, "MAX_UNPACKED_BYTES", 1000)
    data = make_zip({"yt_dlp_plugins/extractor/x.py": "#" * 5000})
    with pytest.raises(plugins.PluginError, match="more than"):
        plugins.install_zip(settings, "bomb.zip", data)


@pytest.mark.parametrize("filename", [".zip", "../..zip", "---.zip"])
def test_bad_names(settings: Settings, filename: str) -> None:
    with pytest.raises(plugins.PluginError, match="name"):
        plugins.install_zip(settings, filename, make_zip({"yt_dlp_plugins/extractor/x.py": ""}))


def test_plugin_names_are_made_safe() -> None:
    assert plugins.plugin_name("C:\\Users\\Joe\\Downloads\\yt-dlp-Foo_Bar v2.zip") == (
        "yt-dlp-foo_bar-v2"
    )


# --- the folder -----------------------------------------------------------------------------


def test_zips_and_broken_plugins_dropped_in_by_hand(settings: Settings) -> None:
    settings.plugin_dir.mkdir(parents=True)
    (settings.plugin_dir / "zipped.zip").write_bytes(
        make_zip({"yt_dlp_plugins/postprocessor/tastebud_pp.py": ""})
    )
    broken = settings.plugin_dir / "broken" / "yt_dlp_plugins" / "extractor"
    broken.mkdir(parents=True)
    (broken / "tastebud_broken.py").write_text("import tastebud_missing_module\n")
    (settings.plugin_dir / "loose-file.py").write_text("")
    (settings.plugin_dir / "not-a-plugin").mkdir()

    report = plugins.load(settings)
    assert any("tastebud_broken" in e and "ModuleNotFoundError" in e for e in report.errors)
    listed = {p.name: p for p in plugins.installed(settings, report)}
    assert set(listed) == {"broken", "not-a-plugin", "zipped.zip"}
    assert listed["zipped.zip"].kind == "zip" and listed["zipped.zip"].valid
    assert not listed["not-a-plugin"].valid


def test_remove(settings: Settings) -> None:
    plugins.install_zip(settings, "p.zip", make_zip({"yt_dlp_plugins/extractor/x.py": ""}))
    with pytest.raises(plugins.PluginNotFoundError):
        plugins.remove(settings, "../p")
    plugins.remove(settings, "p")
    assert plugins.installed(settings) == []
    with pytest.raises(plugins.PluginNotFoundError):
        plugins.remove(settings, "p")


# --- restarts -------------------------------------------------------------------------------


def test_restart_waits_for_queued_jobs(factory, settings: Settings) -> None:
    order: list[str] = []
    restarted = threading.Event()

    def on_restart() -> None:
        order.append("restart")
        restarted.set()

    runner = jobs.JobRunner(factory, settings, None, on_restart=on_restart)
    runner.run_job = lambda job_id: order.append(f"job {job_id}")
    runner.start()
    try:
        runner.submit(1)
        runner.request_restart()
        runner.request_restart()  # only once
        runner.submit(2)  # queued after the restart: it carries over to the next start
        assert restarted.wait(5)
    finally:
        runner.stop()
    assert order[:2] == ["job 1", "restart"]
    assert order.count("restart") == 1
    assert runner.restart_pending


def test_restart_without_a_worker_does_nothing(factory, settings: Settings) -> None:
    runner = jobs.JobRunner(factory, settings, None)
    runner.request_restart()  # no on_restart: just logs (tests and tools)
    assert runner.restart_pending


# --- API ------------------------------------------------------------------------------------


def test_plugin_api(client: TestClient, auth: dict[str, str], settings: Settings) -> None:
    data = make_zip({"yt_dlp_plugins/extractor/tastebud_api.py": ""})
    response = client.post(
        "/api/plugins",
        params={"name": "api-plugin.zip"},
        content=data,
        headers={**auth, "Content-Type": "application/zip"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["restart_pending"] is True
    assert body["folder"] == str(settings.plugin_dir)
    assert [p["name"] for p in body["plugins"]] == ["api-plugin"]
    assert body["plugins"][0]["loaded"] == []  # loads after the restart

    bad = client.post("/api/plugins", params={"name": "x.zip"}, content=b"nope", headers=auth)
    assert bad.status_code == 400
    assert client.delete("/api/plugins/api-plugin", headers=auth).status_code == 204
    assert client.delete("/api/plugins/api-plugin", headers=auth).status_code == 404
    assert client.post("/api/plugins/reload", headers=auth).status_code == 202
    assert client.get("/api/plugins", headers=auth).json()["plugins"] == []


def test_plugin_api_shows_the_pypi_install(tmp_path: Path, auth: dict[str, str]) -> None:
    from app.main import create_app
    from tests.conftest import make_settings

    settings = make_settings(tmp_path, extra_pip_packages="yt-dlp-foo")
    settings.data_dir.mkdir(parents=True)
    (settings.data_dir / plugins.PIP_STATUS_FILE).write_text(
        json.dumps({"packages": ["yt-dlp-foo"], "ok": False, "output": "No matching"})
    )
    with TestClient(create_app(settings)) as client:
        pip = client.get("/api/plugins", headers=auth).json()["pip"]
    assert pip == {"packages": ["yt-dlp-foo"], "ok": False, "output": "No matching"}
    # Once EXTRA_PIP_PACKAGES is cleared, the old result isn't shown.
    with TestClient(create_app(make_settings(tmp_path))) as client:
        assert client.get("/api/plugins", headers=auth).json()["pip"] is None


def test_upload_size_limit(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugins, "MAX_ZIP_BYTES", 100)
    response = client.post(
        "/api/plugins", params={"name": "x.zip"}, content=b"x" * 500, headers=auth
    )
    assert response.status_code == 413


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/plugins"),
        ("POST", "/api/plugins?name=x.zip"),
        ("DELETE", "/api/plugins/x"),
        ("POST", "/api/plugins/reload"),
    ],
)
def test_plugin_api_needs_the_token(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path).status_code == 401


# --- PyPI -----------------------------------------------------------------------------------


def test_pip_package_specs() -> None:
    assert packages("") == []
    assert packages(" yt-dlp-foo, bar[extra1,extra2]>=1.2  baz==3 ") == [
        "yt-dlp-foo",
        "bar[extra1,extra2]>=1.2",
        "baz==3",
    ]


@pytest.mark.parametrize(
    "raw",
    ["--index-url=http://evil", "-e .", "https://example.com/x.whl", "./local", "/tmp/x"],
)
def test_pip_options_and_urls_are_refused(raw: str) -> None:
    with pytest.raises(ValueError):
        packages(raw)


def test_pip_status_copes_with_a_missing_or_broken_file(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    assert plugins.pip_status(settings) is None
    (tmp_path / plugins.PIP_STATUS_FILE).write_text("{broken")
    assert plugins.pip_status(settings) is None


# --- override plugins ---------------------------------------------------------------------------

OVERRIDE = r"""from yt_dlp.extractor.archiveorg import ArchiveOrgIE


class TastebudOverrideIE(ArchiveOrgIE, plugin_name="tastebud-override"):
    _VALID_URL = r"https?://override\.invalid/(?P<id>\w+)"
"""

# Overrides patch yt-dlp's modules for the whole process, so each check runs in a fresh one.
PROBE = """\
import json, sys, types
from pathlib import Path
from app.services import plugins
report = plugins.load(types.SimpleNamespace(plugin_dir=Path(sys.argv[1])))
from yt_dlp.extractor import gen_extractor_classes
matched = [c.IE_NAME for c in gen_extractor_classes() if c.suitable("https://override.invalid/abc")]
print(json.dumps({
    "classes": [c.__dict__ for c in report.classes],
    "errors": report.errors,
    "matched": matched[0],
}))
"""


def _probe(settings: Settings, lazy: str | None) -> dict:
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k != "YTDLP_NO_LAZY_EXTRACTORS"}
    if lazy is not None:
        env["YTDLP_NO_LAZY_EXTRACTORS"] = lazy
    done = subprocess.run(
        [sys.executable, "-c", PROBE, str(settings.plugin_dir)],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_override_plugins_are_reported_and_used(settings: Settings) -> None:
    """An override (a subclass of a built-in with plugin_name=) is listed with what it
    replaces, and yt-dlp sends its new links to it (lazy extractors are off by default)."""
    plugins.install_zip(
        settings, "override.zip", make_zip({"yt_dlp_plugins/extractor/over.py": OVERRIDE})
    )
    result = _probe(settings, lazy=None)
    [found] = result["classes"]
    assert found["name"] == "TastebudOverrideIE"
    assert found["plugin"] == "override"
    assert found["replaces"] == "archive.org"
    assert found["active"] is True
    assert result["errors"] == []
    assert result["matched"] == "archive.org+tastebud-override"


def test_override_plugins_warn_when_lazy_extractors_hide_them(settings: Settings) -> None:
    plugins.install_zip(
        settings, "override.zip", make_zip({"yt_dlp_plugins/extractor/over.py": OVERRIDE})
    )
    result = _probe(settings, lazy="")  # set but empty: yt-dlp uses lazy extractors
    [found] = result["classes"]
    assert found["active"] is False
    assert "lazy extractors are on" in result["errors"][0]
    assert result["matched"] == "generic"
