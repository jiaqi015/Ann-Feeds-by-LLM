import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location("publish", Path(__file__).resolve().parents[2] / "deploy/publish.py")
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)


def test_github_retry_requires_jd_verification_and_preserves_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(publish, "ROOT", tmp_path)
    (tmp_path / "deploy").mkdir()
    pending = tmp_path / "pending.json"
    pending.write_text(json.dumps({"release": "rel-12345678"}))
    check = Mock(side_effect=[SystemExit("Wrong JD version"), None, None])
    push = Mock(side_effect=[SystemExit("Offline"), None])
    monkeypatch.setattr(publish, "verify", check)
    monkeypatch.setattr(publish, "publish_github", push)
    with pytest.raises(SystemExit):
        publish.finish(pending)
    push.assert_not_called()
    with pytest.raises(SystemExit):
        publish.finish(pending)
    assert pending.exists()
    publish.finish(pending)
    assert not pending.exists()
    assert check.call_count == 3
    assert push.call_count == 2


def test_remote_tag_must_point_to_same_commit(monkeypatch):
    commit = "a" * 40
    tag = "refs/tags/jd-rel-12345678"
    refs = f"{commit} refs/heads/main\n{'b' * 40} {tag}"
    git = Mock(side_effect=["", refs])
    monkeypatch.setattr(publish, "git", git)
    with pytest.raises(SystemExit, match="GitHub commit mismatch"):
        publish.publish_github({"release": "rel-12345678", "marker": {"commit": commit}})
    git.assert_any_call("push", "--atomic", "--no-follow-tags", "origin", commit + ":refs/heads/main", commit + ":" + tag)

def test_receipt_exists_before_jd_switch_and_survives_lost_response(tmp_path, monkeypatch):
    marker = {"commit": "a" * 40}
    pending = tmp_path / "pending.json"
    monkeypatch.setattr(publish, "remote", lambda _: "/srv/f1-site/releases/rel-previous")
    receipt = publish.prepare(pending, marker)
    assert json.loads(pending.read_text()) == receipt
    assert receipt["marker"] == marker
    assert receipt["release"] != "rel-previous"
    monkeypatch.setattr(publish, "repo_check", lambda: marker["commit"])
    finish = Mock()
    monkeypatch.setattr(publish, "finish", finish)
    with pytest.raises(SystemExit, match="previous build"):
        publish.publish(Mock(resume=True, abort=False), pending)
    finish.assert_not_called()
    monkeypatch.setattr(publish, "remote", lambda _: "/srv/f1-site/releases/" + receipt["release"])
    publish.publish(Mock(resume=True, abort=False), pending)
    finish.assert_called_once_with(pending)


def test_abort_archives_only_after_fencing_a_pre_switch_release(tmp_path, monkeypatch):
    pending = tmp_path / "ann-publish.json"
    previous = "/srv/f1-site/releases/rel-previous"
    remote = Mock(side_effect=[previous, "changed", publish.subprocess.CalledProcessError(1, "ssh"),
                               "aborted", previous])
    monkeypatch.setattr(publish, "remote", remote)
    monkeypatch.setattr(publish, "repo_check", Mock(side_effect=AssertionError("No GitHub dependency")))
    receipt = publish.prepare(pending, {"commit": "a" * 40})
    with pytest.raises(SystemExit, match="JD changed"):
        publish.abort_pending(pending)
    with pytest.raises(publish.subprocess.CalledProcessError):
        publish.abort_pending(pending)
    assert json.loads(pending.read_text()) == receipt
    publish.publish(Mock(abort=True), pending)
    command = remote.call_args.args[0]
    assert "flock -n" in command and previous in command and ".aborted-" + receipt["release"] in command
    assert not pending.exists()
    assert json.loads(next(tmp_path.glob("ann-aborted-*.json")).read_text()) == receipt
    assert publish.prepare(pending, receipt["marker"])["release"] != receipt["release"]


def test_abort_rejects_ambiguous_receipt(tmp_path, monkeypatch):
    pending = tmp_path / "ann-publish.json"
    remote = Mock()
    monkeypatch.setattr(publish, "remote", remote)
    for previous in ("", "/srv/f1-site/releases/rel-12345678", "unexpected"):
        pending.write_text(json.dumps({"release": "rel-12345678", "previous": previous}))
        with pytest.raises(SystemExit, match="previous"):
            publish.abort_pending(pending)
        assert pending.exists()
    remote.assert_not_called()
