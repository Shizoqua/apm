"""Unit tests for ``apm outdated --format json``."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from apm_cli.cli import cli
from apm_cli.deps.lockfile import LockedDependency, LockFile
from apm_cli.models.dependency.types import GitReferenceType, RemoteRef

pytestmark = [pytest.mark.component, pytest.mark.promise("P-OWN-read-only-lockfile-path")]

_PATCH_LOCKFILE = "apm_cli.deps.lockfile.LockFile"
_PATCH_GET_LOCKFILE_PATH = "apm_cli.deps.lockfile.get_lockfile_path"
_PATCH_MIGRATE = "apm_cli.deps.lockfile.migrate_lockfile_if_needed"
_PATCH_DOWNLOADER = "apm_cli.deps.github_downloader.GitHubPackageDownloader"
_PATCH_AUTH = "apm_cli.core.auth.AuthResolver"
_PATCH_GET_APM_DIR = "apm_cli.core.scope.get_apm_dir"


def _lockfile(deps):
    lf = LockFile()
    lf.dependencies = deps
    return lf


def _dep(repo_url, resolved_ref, source=None):
    return LockedDependency(
        repo_url=repo_url, resolved_ref=resolved_ref, resolved_commit="aaa", source=source
    )


def _tag(name):
    return RemoteRef(name=name, ref_type=GitReferenceType.TAG, commit_sha="abc123")


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Invoke ``apm outdated`` with the given lockfile and remote tag lists."""
    monkeypatch.chdir(tmp_path)

    def _run(args, lockfile, remote_refs=()):
        downloader = MagicMock()
        downloader.list_remote_refs.side_effect = list(remote_refs)
        with (
            patch(_PATCH_LOCKFILE) as lf_cls,
            patch(_PATCH_GET_APM_DIR, return_value=Path(tmp_path)),
            patch(_PATCH_GET_LOCKFILE_PATH, return_value=tmp_path / "apm.lock.yaml"),
            patch(_PATCH_MIGRATE),
            patch(_PATCH_DOWNLOADER, return_value=downloader),
            patch(_PATCH_AUTH),
        ):
            lf_cls.read.return_value = lockfile
            return CliRunner().invoke(cli, ["outdated", *args])

    return _run


def _assert_empty_document(stdout):
    doc = json.loads(stdout)
    assert (doc["schema_version"], doc["command"], doc["ok"]) == (1, "outdated", True)
    assert doc["dependencies"] == []


def test_json_lists_outdated_and_up_to_date_rows(run):
    deps = {
        "org/alpha": _dep("org/alpha", "v1.0.0"),
        "org/beta": _dep("org/beta", "v2.0.0"),
    }
    refs = [[_tag("v2.0.0"), _tag("v1.0.0")], [_tag("v2.0.0")]]

    result = run(["--format", "json", "-j", "0"], _lockfile(deps), refs)

    assert result.exit_code == 0
    doc = json.loads(result.stdout)
    assert isinstance(doc.pop("apm_version"), str)
    assert doc == {
        "schema_version": 1,
        "command": "outdated",
        "ok": True,
        "dependencies": [
            {
                "package": "org/alpha",
                "current": "v1.0.0",
                "wanted": None,
                "latest": "v2.0.0",
                "status": "outdated",
                "source": "git tags",
                "outside_constraint": False,
                "error": None,
            },
            {
                "package": "org/beta",
                "current": "v2.0.0",
                "wanted": None,
                "latest": "v2.0.0",
                "status": "up-to-date",
                "source": "git tags",
                "outside_constraint": False,
                "error": None,
            },
        ],
    }


def test_json_keeps_rows_when_all_up_to_date(run):
    deps = {"org/alpha": _dep("org/alpha", "v1.0.0")}

    result = run(["-f", "JSON"], _lockfile(deps), [[_tag("v1.0.0")]])

    assert result.exit_code == 0
    rows = json.loads(result.stdout)["dependencies"]
    assert [row["status"] for row in rows] == ["up-to-date"]


def test_text_mode_is_the_default(run):
    deps = {"org/alpha": _dep("org/alpha", "v1.0.0")}
    refs = [[_tag("v1.0.0")]]

    default = run([], _lockfile(deps), refs)
    explicit = run(["--format", "text"], _lockfile(deps), refs)

    assert default.exit_code == explicit.exit_code == 0
    assert "All dependencies are up-to-date" in default.stdout
    assert default.output == explicit.output


def test_json_without_lockfile_exits_1_with_empty_stdout(run):
    result = run(["-f", "json"], None)

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "No lockfile" in result.stderr


def test_json_with_no_dependencies_prints_empty_document(run):
    result = run(["-f", "json"], _lockfile({}))

    assert result.exit_code == 0
    _assert_empty_document(result.stdout)


def test_json_with_only_local_dependencies_prints_empty_document(run):
    deps = {"./local/pkg": _dep("./local/pkg", "v1.0.0", source="local")}

    result = run(["-f", "json", "--verbose"], _lockfile(deps))

    assert result.exit_code == 0
    _assert_empty_document(result.stdout)


def test_json_maps_placeholder_cells_to_null(run):
    deps = {"org/alpha": _dep("org/alpha", "v1.0.0")}

    result = run(["-f", "json"], _lockfile(deps), [[]])

    assert result.exit_code == 0
    (row,) = json.loads(result.stdout)["dependencies"]
    assert row["status"] == "unknown"
    assert row["latest"] is None


def test_json_origin_conflict_reports_ok_false_and_exits_1(run):
    from apm_cli.deps.outdated_row import OutdatedRow

    deps = {"org/alpha": _dep("org/alpha", "v1.0.0")}
    conflict = OutdatedRow(
        package="org/alpha",
        current="v1.0.0",
        latest="-",
        status="origin-conflict",
        source="marketplace: corp",
        error="org/alpha: marketplace origin changed",
    )

    with patch("apm_cli.commands.outdated._check_deps_with_progress", return_value=[conflict]):
        result = run(["-f", "json"], _lockfile(deps))

    assert result.exit_code == 1
    doc = json.loads(result.stdout)
    assert doc["ok"] is False
    assert [row["status"] for row in doc["dependencies"]] == ["origin-conflict"]
    assert "marketplace origin changed" in result.stderr
