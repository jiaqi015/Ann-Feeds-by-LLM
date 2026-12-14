"""Check the Git index without printing matching credentials."""
import os
import re
import subprocess
import sys
from pathlib import PurePosixPath

BLOCKED = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\..*)?|\.dsh[^/]*|\.ssh|secrets?|credentials[^/]*\.json|"
    r"id_(?:rsa|ed25519).*|[^/]+\.(?:pem|pfx|p12|key|env)|state\.json|chat_log\.jsonl)(?:/|$)"
)
CREDENTIAL = re.compile(
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|(?:github_pat_|gh[pousr]_|sk-|xox[baprs]-)[\w-]{18,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|https?://[^/\s:@]+:[^/\s@]+@"
    rb"|(?i:\b(?:[A-Z0-9_]*(?:API[_-]?KEY|ACCESS[_-]?TOKEN|SECRET[_-]?KEY|PASSWORD)|authorization)"
    rb"""["']?[ \t]*[:=][ \t]*["']?(?:bearer\s+)?[a-z0-9._+/=-]{16,})"""
)


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    blocked = []
    for item in git("ls-files", "-z").split(b"\0"):
        if not item:
            continue
        name = os.fsdecode(item)
        path = PurePosixPath(name)
        if path.is_absolute() or (name != ".env.example" and BLOCKED.search(name)):
            blocked.append(name)
            continue
        data = git("show", ":" + name)
        if name == ".env.example" and any(
            line.partition(b"=")[2].strip() for line in data.splitlines()
            if not line.lstrip().startswith(b"#")
        ):
            blocked.append(name)
        elif CREDENTIAL.search(data):
            blocked.append(name)
    if blocked:
        print("Review possible private files or secrets:", *blocked, sep="\n", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
