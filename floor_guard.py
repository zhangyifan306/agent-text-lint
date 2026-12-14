#!/usr/bin/env python3
"""floor_guard.py — diff 域防降标准门禁（floor-guard 本地适配）。

来源：the constraint-driven-development skill notes
references/floor-guard.md 参考实现（addyosmani/agent-skills
57d90c8b，MIT），2026-12-12 按 P0 接线适配为 Python，与本目录
lint 同风格（纯标准库）。契约与参考实现一致，只扩模式表：

五查（只报降标准方向，收紧静默）：
  1. CONSTRAINTS.md 阈值调低/调松/被删、规则行被删
     （threshold-loosened / threshold-removed / threshold-changed /
       rule-removed；方向读不出时数值变化即报）
  2. 测试被做容易：新增 .skip/.todo/xit/@pytest.mark.skip 等
     （test-made-easier）、测试文件被删（test-deleted）、
     存活测试文件里断言行被删（assertion-removed）
  3. 新增抑制注释（silenced-checker）：
     @ts-ignore/@ts-nocheck/eslint-disable/biome-ignore/# noqa/
     # type: ignore/pylint: disable/ruff: noqa/istanbul ignore/
     nosemgrep/gitleaks:allow/Stryker disable
  4. 未完成 stub / 空 catch / 空 except（unfinished-work）
  5. CONSTRAINTS.md 新增 Exceptions 行（new-exception，
     行首 ID 形如 W1/E1/EXC-1）

输入：merge base 与工作树之间的 diff（新增+删除行，含未跟踪文件）。
  python3 floor_guard.py [--repo DIR] [--base REF]   # 默认 base=HEAD
                                                     # （提交前检查口径：
                                                     #  已暂存+未暂存+未跟踪）
  python3 floor_guard.py --diff-file FILE|-          # 直接吃 unified diff
                                                     # （种子 diff 验收/测试用）

豁免：仓库根 .constraintsignore（每行一个 glob，# 开头为注释），
命中路径不查——真例外走可追踪文件，不走悄悄降标准。

退出码：0 干净；1 至少一处降标准（阻断）；2 门禁跑不起来
（非 git 仓、无 merge base、diff 输入不可读等）。
**2 不许读作 0**：调用方（justfile/提交流程）必须把 2 当失败停下，
不许 `|| true` 吞掉。报告只给规则与位置，不回显命中行原文
（命中行常带密钥形态值）。
"""

import argparse
import fnmatch
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Line:
    file: str
    line: int
    text: str
    old_path: str = ""


# ---------------------------------------------------------------------------
# diff 解析（与参考实现同口径：---/+++ 只在文件头段是头，hunk 内是内容）
# ---------------------------------------------------------------------------


def parse_diff(diff: str) -> tuple[list[Line], list[Line], list[str]]:
    added: list[Line] = []
    removed: list[Line] = []
    deleted: list[str] = []
    file = old_file = ""
    in_header = False
    old_line = new_line = 0

    def path_of(s: str) -> str:
        return re.sub(r"^[ab]/", "", s).rstrip("\t")

    for line in diff.split("\n"):
        if line.startswith("diff "):
            in_header = True
        elif line.startswith("@@"):
            in_header = False
            m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            if m:
                old_line, new_line = int(m.group(1)), int(m.group(2))
        elif in_header:
            if line.startswith("--- "):
                old_file = path_of(line[4:])
            elif line.startswith("+++ "):
                new_file = path_of(line[4:])
                file = old_file if new_file == "/dev/null" else new_file
                if new_file == "/dev/null":
                    deleted.append(file)
        elif line.startswith("+"):
            added.append(Line(file, new_line, line[1:]))
            new_line += 1
        elif line.startswith("-"):
            removed.append(Line(file, old_line, line[1:], old_path=old_file))
            old_line += 1
        elif line.startswith(" "):
            old_line += 1
            new_line += 1
    return added, removed, deleted


# ---------------------------------------------------------------------------
# 五查
# ---------------------------------------------------------------------------

SUPPRESSIONS = re.compile(
    r"@ts-ignore|@ts-nocheck|eslint-disable|biome-ignore|# *noqa"
    r"|# *type: *ignore|pylint: *disable|ruff: *noqa|istanbul ignore"
    r"|nosemgrep|gitleaks:allow|Stryker disable"
)
STUBS = re.compile(
    r"throw new (Error|NotImplemented).*[Nn]ot implemented"
    r"|raise NotImplementedError"
    r"|catch\s*\(\w*\)\s*\{\s*\}|catch\s*\{\s*\}"
    r"|except[^:]*:\s*pass\b"
    r"|\bTODO\b|\bpass\s*# *stub"
)
SKIPS = re.compile(
    r"\.(skip|todo)\b|\bxit\(|\bxdescribe\(|@pytest\.mark\.skip"
    r"|@unittest\.skip|t\.Skip\("
)
EXCEPTION_ROW = re.compile(r"^\| *(?:W|E)\d+ *\||^\| *EXC-\d+ *\|")
ASSERTION = re.compile(r"\b(expect|assert|should)\b")


def is_test(f: str) -> bool:
    return bool(re.search(r"\.(test|spec)\.|_test\.|test_", f))


def is_constraints(f: str) -> bool:
    return f.endswith("CONSTRAINTS.md")


def check_diff(diff: str, ignore_globs: list[str] | None = None) -> list[tuple[str, str]]:
    """返回 [(rule, where), ...]；where 只含文件:行号，不含行原文。"""
    ignore_globs = ignore_globs or []

    def ignored(f: str) -> bool:
        return any(fnmatch.fnmatch(f, g) for g in ignore_globs)

    added, removed, deleted = parse_diff(diff)
    added = [l for l in added if not ignored(l.file)]
    removed = [l for l in removed if not ignored(l.file)]
    deleted = [f for f in deleted if not ignored(f)]

    findings: list[tuple[str, str]] = []

    def flag(rule: str, where: str) -> None:
        findings.append((rule, where))

    def at(l: Line) -> str:
        return f"{l.file}:{l.line}"

    def at_base(l: Line) -> str:
        return f"{l.old_path or l.file}:{l.line} (removed)"

    for l in added:
        if SUPPRESSIONS.search(l.text):
            flag("silenced-checker", at(l))
        if STUBS.search(l.text):
            flag("unfinished-work", at(l))
        if SKIPS.search(l.text):
            flag("test-made-easier", at(l))
        if is_constraints(l.file) and EXCEPTION_ROW.match(l.text.strip()):
            flag("new-exception", at(l))

    for f in deleted:
        if is_test(f):
            flag("test-deleted", f"{f} (file deleted)")
    for l in removed:
        if is_test(l.file) and l.file not in deleted and ASSERTION.search(l.text):
            flag("assertion-removed", at_base(l))

    findings.extend(_check_constraints(added, removed, at, at_base))
    return findings


def _rule_key(t: str) -> str | None:
    s = t.strip()
    if s.startswith("|"):
        cells = [c.strip() for c in s.split("|") if c.strip()]
        return cells[0] if cells else ""
    if re.match(r"^[-*] ", s):
        return s[2:].split(":")[0].strip()
    return None


_MIN_BEFORE = re.compile(
    r"(>=|>|≥|at least|minimum|\bmin\b|no less than|not fall|not drop)\s*$"
)
_MAX_BEFORE = re.compile(
    r"(<=|<|≤|at most|maximum|\bmax\b|no more than|under|below|not grow|not exceed)\s*$"
)
_MIN_AFTER = re.compile(r"^\s*\S*\s*(?:\|\s*)?(or more|or higher|must not fall|must not drop)")
_MAX_AFTER = re.compile(r"^\s*\S*\s*(?:\|\s*)?(or less|or lower|must not grow|must not exceed)")


def _thresholds(t: str) -> list[tuple[float, str | None]]:
    out: list[tuple[float, str | None]] = []
    for m in re.finditer(r"\d+(?:\.\d+)?", t):
        before = t[max(0, m.start() - 24):m.start()].lower()
        after = t[m.end():m.end() + 40].lower()
        if _MIN_BEFORE.search(before) or _MIN_AFTER.search(after):
            direction: str | None = "min"
        elif _MAX_BEFORE.search(before) or _MAX_AFTER.search(after):
            direction = "max"
        else:
            direction = None
        out.append((float(m.group(0)), direction))
    return out


def _check_constraints(added, removed, at, at_base) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    removed_rules = [
        l for l in removed if is_constraints(l.file) and _rule_key(l.text) is not None
    ]
    added_rules = [
        l for l in added if is_constraints(l.file) and _rule_key(l.text) is not None
    ]
    for r in removed_rules:
        match = next(
            (x for x in added_rules if _rule_key(x.text) == _rule_key(r.text)), None
        )
        if match is None:
            # 删 Exceptions 行是收紧，静默；删普通规则行报 rule-removed
            if not EXCEPTION_ROW.match(r.text.strip()):
                findings.append(("rule-removed", at_base(r)))
            continue
        before, after = _thresholds(r.text), _thresholds(match.text)
        verdict = None
        for direction in ("min", "max", None):
            was = [n for n, d in before if d == direction]
            now = [n for n, d in after if d == direction]
            for i, b in enumerate(was):
                if verdict:
                    break
                if i >= len(now):
                    verdict = "threshold-removed"
                elif now[i] == b:
                    continue
                elif (
                    (direction == "min" and now[i] < b)
                    or (direction == "max" and now[i] > b)
                    or direction is None
                ):
                    verdict = "threshold-loosened" if direction else "threshold-changed"
        if verdict:
            findings.append((verdict, f"{at_base(r)} -> {at(match)}"))
    return findings


# ---------------------------------------------------------------------------
# git 输入（跑不起来一律 exit 2，绝不读作干净）
# ---------------------------------------------------------------------------


class GuardError(Exception):
    pass


def _git(repo: Path, args: list[str], diff_exit: bool = False) -> str:
    try:
        r = subprocess.run(
            # core.quotePath=false：中文等非 ASCII 路径不加引号转义，
            # 否则 ls-files/diff 给出的路径无法回喂 git、位置也读不懂
            ["git", "-c", "core.quotePath=false", *args],
            cwd=repo, capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GuardError(f"git {' '.join(args)} 执行失败: {e}") from e
    if r.returncode == 0:
        return r.stdout
    # git diff --no-index 两边不同即 exit 1，是新文件的正常情形
    if diff_exit and r.returncode == 1 and r.stdout:
        return r.stdout
    raise GuardError(
        f"git {' '.join(args)} 失败 (exit {r.returncode}): {r.stderr.strip()[:200]}"
    )


def collect_diff(repo: Path, base: str) -> tuple[str, Path]:
    top = _git(repo, ["rev-parse", "--show-toplevel"]).strip()
    if not top:
        raise GuardError("不在 git 工作树内")
    top_path = Path(top)
    merge_base = _git(top_path, ["merge-base", base, "HEAD"]).strip()
    if not merge_base:
        raise GuardError(f"与 {base} 无 merge base")
    tracked = _git(top_path, ["diff", "--unified=0", merge_base, "--"])
    untracked_files = _git(
        top_path, ["ls-files", "--others", "--exclude-standard", "-z"]
    )
    parts = [tracked]
    for f in untracked_files.split("\0"):
        if f:
            parts.append(
                _git(
                    top_path,
                    ["diff", "--no-index", "--unified=0", "/dev/null", f],
                    diff_exit=True,
                )
            )
    return "\n".join(parts), top_path


def load_ignore(top: Path) -> list[str]:
    p = top / ".constraintsignore"
    if not p.is_file():
        return []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise GuardError(f".constraintsignore 不可读: {e}") from e
    return [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="floor-guard：diff 域五查防悄悄降标准。退出码 0 干净 / 1 违规 / 2 跑不起来（2 不许读作 0）。"
    )
    parser.add_argument("--repo", default=".", help="git 仓库目录（默认当前目录）")
    parser.add_argument(
        "--base", default="HEAD",
        help="merge base 基准 ref（默认 HEAD：提交前查已暂存+未暂存+未跟踪）",
    )
    parser.add_argument(
        "--diff-file", default=None,
        help="直接读 unified diff 文件（- 为 stdin）；与 --repo/--base 互斥",
    )
    args = parser.parse_args(argv)

    try:
        if args.diff_file:
            if args.diff_file == "-":
                diff = sys.stdin.read()
            else:
                try:
                    diff = Path(args.diff_file).read_text(encoding="utf-8")
                except OSError as e:
                    raise GuardError(f"diff 输入不可读: {args.diff_file}: {e}") from e
            ignore: list[str] = []
        else:
            repo = Path(args.repo)
            if not repo.is_dir():
                raise GuardError(f"仓库目录不存在: {args.repo}")
            diff, top = collect_diff(repo, args.base)
            ignore = load_ignore(top)
    except GuardError as e:
        print(f"floor-guard: 无法运行（exit 2，不许读作干净）: {e}", file=sys.stderr)
        return 2

    findings = check_diff(diff, ignore)
    if not findings:
        print("floor-guard: clean")
        return 0
    print(f"floor-guard: {len(findings)} floor violation(s):", file=sys.stderr)
    for rule, where in findings:
        print(f"  [{rule}] {where}", file=sys.stderr)
    if any(r == "rule-removed" for r, _ in findings):
        print(
            "\nrule-removed 也可能是规则改名：改名与改阈值分两个提交。",
            file=sys.stderr,
        )
    if any(r == "threshold-removed" for r, _ in findings):
        print(
            "\nthreshold-removed 也可能是数字增删了方向词（'>= 80%' 变 '80%' 或反之）：先对两行再下结论。",
            file=sys.stderr,
        )
    print(
        "\n以上均为降标准动作。改代码，或走可追踪的 Exceptions 登记。",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
