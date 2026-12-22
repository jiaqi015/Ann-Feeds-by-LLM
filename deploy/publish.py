"""Publish a committed snapshot to JD, then push that commit and its tag to GitHub."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://github.com/jiaqi015/Ann-Feeds-by-LLM.git"
SITE = "https://keopenday.com/f1/"
CURRENT = "/srv/f1-site/current"
LIVE = "/var/lib/f1-site/data/content.json"
MAIN = "refs/heads/main"


def output(*args, **opts):
    return subprocess.check_output(args, **opts).decode().strip()


def git(*args):
    return output("git", *args)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def remote(command):
    return output("ssh", "-o", "BatchMode=yes", "jd-openclaw", command)


def repo_check():
    require(git("remote", "get-url", "--push", "--all", "origin") == ORIGIN, "Unexpected push target")
    require(git("remote", "get-url", "origin") == ORIGIN, "Unexpected origin")
    require(git("branch", "--show-current") == "main", "Publish from main")
    require(not git("status", "--porcelain"), "Commit changes before publishing")
    git("fetch", "--no-tags", "origin", "main")
    git("merge-base", "--is-ancestor", "FETCH_HEAD", "HEAD")
    return git("rev-parse", "HEAD")


def verify(receipt):
    release = receipt["release"]
    require(re.fullmatch(r"rel-[a-zA-Z0-9]{8}", release), "Invalid JD release")
    require(remote("readlink -f " + CURRENT) == "/srv/f1-site/releases/" + release, "JD release changed")
    marker = json.loads(remote("cat " + CURRENT + "/build.json"))
    require(marker == receipt["marker"], "JD build marker mismatch")
    require(remote("sha256sum " + LIVE).split()[0] == marker["content"], "JD content mismatch")
    curl = ["curl", "-fsS", "--max-time", "30", "--retry", "2", "-H", "DNT: 1"]
    health = json.loads(output(*curl, SITE + "api/health"))
    require(health.get("ok") and health.get("engine") and health.get("llm"), "Service unavailable")
    posts = json.loads(output(*curl, "--compressed", SITE + "api/bootstrap"))["posts"]
    # The build marker covers the immutable base. Independently replay the approved
    # daily additions against that exact file when verifying the public list.
    hashes = remote("""cd /srv/f1-site/current && PYTHONPATH=backend/src python3 -B - <<'PY'
import hashlib, json
from pathlib import Path
from anzhu.shared.daily_feed import merge_daily
def checksum(data):
    return hashlib.sha256(json.dumps(data["posts"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
data = json.loads(Path("backend/data/content.json").read_bytes())
print(checksum(data))
folder = Path("/var/lib/f1-daily/public")
if folder.is_dir():
    data = merge_daily(data, folder)
print(checksum(data))
PY""").split()
    require(len(hashes) == 2 and hashes[0] == marker["posts"], "Release post mismatch")
    require(post_hash(posts) == hashes[1], "Public feed mismatch")
    require(output(*curl, "-o", os.devnull, "-w", "%{http_code}", SITE) == "200", "Page unavailable")
    print("JD verified", release, len(posts), "posts", flush=True)


def post_hash(posts):
    return hashlib.sha256(json.dumps(posts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def publish_github(receipt):
    commit = receipt["marker"]["commit"]
    require(re.fullmatch("[a-f0-9]{40}", commit), "Invalid commit")
    tag = "refs/tags/jd-" + receipt["release"]
    git("push", "--atomic", "--no-follow-tags", "origin", commit + ":" + MAIN, commit + ":" + tag)
    refs = dict(line.split()[::-1] for line in git("ls-remote", "origin", MAIN, tag).splitlines())
    require(refs.get(MAIN) == refs.get(tag) == commit, "GitHub commit mismatch")
    require(remote("readlink -f " + CURRENT).endswith("/" + receipt["release"]), "JD release changed")
    print("GitHub verified", commit, tag, flush=True)


def prepare(pending, marker):
    receipt = {"release": "rel-" + secrets.token_hex(4), "marker": marker,
               "previous": remote("readlink -f " + CURRENT)}
    scratch = pending.with_suffix(".tmp")
    with scratch.open("w") as stream:
        json.dump(receipt, stream)
        stream.flush()
        os.fsync(stream.fileno())
    scratch.replace(pending)
    return receipt


def abort_pending(pending):
    require(pending.exists(), "No pending release")
    receipt = json.loads(pending.read_text())
    release = receipt.get("release", "")
    previous = receipt.get("previous", "")
    require(re.fullmatch(r"rel-[a-zA-Z0-9]{8}", release), "Invalid JD release")
    require(re.fullmatch(r"/srv/f1-site/releases/rel-[a-zA-Z0-9]{8}", previous)
            and previous != "/srv/f1-site/releases/" + release, "Invalid previous release")
    # Fence a delayed SSH switch under the same lock as deploy-f1.sh.
    result = remote(f"""set -eu
        cd /srv/f1-site
        exec 9>deploy.lock
        flock -n 9
        if [ "$(readlink -f current)" = "{previous}" ]; then
            touch ".aborted-{release}"
            echo aborted
        else
            echo changed
        fi""")
    require(result == "aborted", "JD changed. Check the active build and use --resume if switched.")
    archive = pending.with_name(f"ann-aborted-{release}-{secrets.token_hex(4)}.json")
    pending.rename(archive)
    print("Archived", archive, "Run a fresh publish with the original content selection.")


def finish(pending):
    receipt = json.loads(pending.read_text())
    verify(receipt)
    publish_github(receipt)
    with (ROOT / "deploy/history.log").open("a") as history:
        history.write(json.dumps(receipt, sort_keys=True) + "\n")
    pending.unlink()


def publish(args, pending):
    if args.abort:
        abort_pending(pending)
        return
    commit = repo_check()
    if args.resume:
        require(pending.exists(), "No pending release")
        receipt = json.loads(pending.read_text())
        require(receipt["marker"]["commit"] == commit, "Check out the pending commit first")
        if receipt.get("previous") and remote("readlink -f " + CURRENT) == receipt["previous"]:
            raise SystemExit("JD still points to the previous build. Use --abort before a fresh publish.")
        finish(pending)
        return
    require(not pending.exists(), "Pending release. Use --resume after switching or --abort before switching")
    subprocess.run([sys.executable, "scripts/check_secrets.py"], check=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for revision in git("rev-list", "FETCH_HEAD..HEAD").splitlines():
            index = {**os.environ, "GIT_INDEX_FILE": str(work / "index")}
            subprocess.run(["git", "read-tree", revision], check=True, env=index)
            subprocess.run([sys.executable, "scripts/check_secrets.py"], check=True, env=index)
        archive = work / "code.tar"
        git("archive", "--format=tar", "-o", str(archive), commit)
        subprocess.run(["tar", "-xf", archive, "-C", work], check=True)
        subprocess.run(["bash", "run-tests.sh"], cwd=work, check=True,
                       env={**os.environ, "ANZU_LLM_API_KEY": "", "ANZU_DSH_ENABLED": "0"})
        current = remote("sha256sum " + LIVE).split()[0]
        source = args.content
        if not source:
            source = work / "live.json"
            with source.open("wb") as handle:
                subprocess.run(["ssh", "-o", "BatchMode=yes", "jd-openclaw", "cat " + LIVE],
                               stdout=handle, check=True)
        candidate = work / "candidate"
        subprocess.run([sys.executable, "deploy/build_release.py", "--content", source.resolve(),
                        "--output", candidate], cwd=work, check=True)
        data = (candidate / "backend/data/content.json").read_bytes()
        marker = {"commit": commit, "content": hashlib.sha256(data).hexdigest(),
                  "posts": post_hash(json.loads(data)["posts"])}
        require(args.content or marker["content"] == current, "Unexpected change in live data")
        (candidate / "build.json").write_text(json.dumps(marker) + "\n")
        print("Candidate", marker, flush=True)
        if args.check:
            return
        require(git("rev-parse", "HEAD") == commit, "Local commit changed")
        receipt = prepare(pending, marker)
        env = {**os.environ, "F1_RELEASE_NAME": receipt["release"], "F1_PREVIOUS": receipt["previous"],
               "F1_EXPECTED_CONTENT_SHA256": current,
               "F1_KEEP_CONTENT": "0" if args.content else "1", "F1_HEALTH_PATH": "/api/health"}
        log = output("bash", "deploy/deploy-f1.sh", "service", candidate, cwd=work, env=env)
        match = re.search(r"^current=/srv/f1-site/releases/(rel-[a-zA-Z0-9]{8})$", log, re.M)
        require(match and match[1] == receipt["release"], "Wrong or missing JD receipt")
        finish(pending)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("content", nargs="?", type=Path, help="Explicitly approved replacement feed")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Build and test only")
    mode.add_argument("--resume", action="store_true", help="Recheck JD and finish the GitHub push")
    mode.add_argument("--abort", action="store_true", help="Archive a failed pre-switch release")
    args = parser.parse_args()
    require(not ((args.resume or args.abort) and args.content), "Recovery does not accept new content")
    os.chdir(ROOT)
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    state = Path(git("rev-parse", "--git-dir"))
    with (state / "ann-publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = state / "ann-publish.json"
        try:
            publish(args, pending)
        except subprocess.CalledProcessError as error:
            raise SystemExit("Command failed: " + str(error.cmd[0])) from error
        finally:
            if pending.exists():
                print("Release pending. Use --resume after switching or --abort before switching.", file=sys.stderr)


if __name__ == "__main__":
    main()
