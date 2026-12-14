#!/usr/bin/env python3
"""Optional pre-commit gate.

Runs three checks; any failure blocks the commit (exit 1):
  1. full agent-text-lint test suite (unittest discover)
  2. secret_scan over the staged (index) file contents
  3. ledger_check on the default ledger + MEMORY.md, when present

Install:  ln -s ../../hooks/pre-commit.py .git/hooks/pre-commit
Manual:   python3 hooks/pre-commit.py [--files a.md b.py]
Bypass a single commit with git commit --no-verify.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

LINT_DIR = Path(__file__).resolve().parent.parent


def run(label, cmd, cwd=None):
    print(f"[pre-commit] {label} ...", flush=True)
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    tail = (p.stdout + p.stderr).strip().splitlines()
    for line in tail[-15:]:
        print(f"  {line}")
    ok = p.returncode == 0
    print(f"[pre-commit] {label}: {'PASS' if ok else 'FAIL (exit %d)' % p.returncode}")
    return ok


def staged_files():
    p = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACM"],
        capture_output=True, text=True)
    return [f for f in p.stdout.split("\0") if f]


def secret_scan_staged(files):
    if not files:
        print("[pre-commit] secret_scan: 无暂存文件，跳过")
        return True
    with tempfile.TemporaryDirectory(prefix="precommit-scan-") as td:
        paths = []
        for f in files:
            blob = subprocess.run(["git", "show", f":{f}"], capture_output=True)
            if blob.returncode != 0:
                continue
            if b"\0" in blob.stdout[:8192]:  # 二进制跳过
                continue
            dest = Path(td) / f
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob.stdout)
            paths.append(str(dest))
        if not paths:
            print("[pre-commit] secret_scan: 暂存均为二进制/不可读，跳过")
            return True
        return run(f"secret_scan（{len(paths)} 个暂存文件）",
                   [sys.executable, str(LINT_DIR / "secret_scan.py"), *paths])


def main(argv):
    results = []
    results.append(("lint 测试", run(
        "lint 测试 (unittest discover)",
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=str(LINT_DIR))))
    if argv[:1] == ["--files"] and len(argv) > 1:
        results.append(("secret_scan", run(
            f"secret_scan（指定 {len(argv) - 1} 个文件）",
            [sys.executable, str(LINT_DIR / "secret_scan.py"), *argv[1:]])))
    else:
        results.append(("secret_scan", secret_scan_staged(staged_files())))
    results.append(("ledger_check", run(
        "ledger_check",
        [sys.executable, str(LINT_DIR / "ledger_check.py")])))
    failed = [name for name, ok in results if not ok]
    if failed:
        print(f"\n[pre-commit] 阻断提交：{'、'.join(failed)} 未通过。"
              "修复后重新 git add 再提交；紧急绕过：git commit --no-verify（须说明原因）。",
              file=sys.stderr)
        return 1
    print("[pre-commit] 三项全过，放行提交。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
