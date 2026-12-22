"""Read-only Git credential gate. Reports paths and rules, never matched values."""
import argparse
import json
import re
import subprocess
from pathlib import PurePosixPath

PATTERN = r"(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{50,}|sk-(proj-|live-|test-)?[A-Za-z0-9_-]{32,}|AKIA[0-9A-Z]{16}|-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----|sb_secret_[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{20,}|AIza[A-Za-z0-9_-]{35})"
CREDENTIAL = re.compile(PATTERN)
SAFE_ENV = (".example", ".sample", ".template", ".dist")
KEY_EXTENSIONS = {".pem", ".key", ".p12", ".pfx"}

def git(root, args, allowed=(0,)):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=120)
    if result.returncode not in allowed:
        raise RuntimeError("Git inspection failed")
    return result.stdout

def split_paths(raw):
    return [p.decode("utf-8", "replace") for p in raw.split(b"\0") if p]

def sensitive_path(path):
    p = PurePosixPath(path)
    name = p.name.lower()
    return ((name == ".env" or name.startswith(".env.")) and not name.endswith(SAFE_ENV)) or p.suffix.lower() in KEY_EXTENSIONS

def scan(root, staged=False, history=False):
    if staged and history:
        raise ValueError("Select either staged or history mode")
    ref = "HEAD"
    if staged:
        paths = split_paths(git(root, ["ls-files", "--cached", "-z"]))
        args = ["grep", "--cached", "-I", "-l", "-z", "-E", "-e", PATTERN, "--"]
    else:
        paths = split_paths(git(root, ["ls-tree", "-r", "--name-only", "-z", ref]))
        args = ["grep", "-I", "-l", "-z", "-E", "-e", PATTERN, ref, "--"]
    matches = split_paths(git(root, args, allowed=(0, 1)))
    if not staged:
        matches = [p.removeprefix(ref + ":") for p in matches]
    findings = [{"rule": "sensitive_tracked_file", "path": CREDENTIAL.sub("[REDACTED]", p)} for p in sorted(set(paths)) if sensitive_path(p)]
    findings += [{"rule": "credential_signature", "path": CREDENTIAL.sub("[REDACTED]", p)} for p in sorted(set(matches))]
    history_count = None
    if history:
        if git(root, ["rev-parse", "--is-shallow-repository"]).strip() == b"true":
            raise RuntimeError("History scan requires full history")
        commits = git(root, ["log", "--all", "--full-history", "--format=%H", "-G", PATTERN, "--"]).splitlines()
        history_count = len(set(commits))
    return {"decision": "REVIEW" if findings or history_count else "NO_SIGNAL", "tracked_files": len(set(paths)), "findings": findings, "history_matching_commits": history_count, "scope": "index" if staged else "HEAD", "coverage": "signature_only"}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("repository", nargs="?", default=".")
    p.add_argument("--staged", action="store_true")
    p.add_argument("--history", action="store_true")
    args = p.parse_args()
    try:
        report = scan(args.repository, args.staged, args.history)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        print(json.dumps({"decision": "INCOMPLETE", "reason": "Git inspection unavailable or timed out"}))
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return int(report["decision"] != "NO_SIGNAL")

if __name__ == "__main__":
    raise SystemExit(main())
