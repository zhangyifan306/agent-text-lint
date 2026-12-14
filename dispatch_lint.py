#!/usr/bin/env python3
"""dispatch_lint.py — 派活纪律机检（全部警告级，不阻断）。

查两类 2026-12-11 夜落地的可机械化纪律：
  (a) 通道台账并发：同一网页通道（Gemini 9222 / Claude 9223）同时只许
      一个子代理持有。台账判断类行带时刻区间时，两行同通道同日时间
      重叠报警告；台账只有日期无时刻时，同日同通道多条判断行报
      「时刻缺失、并发不可判」警告（补时刻后可精确判定）。例外原因
      写明排队/顺序/独占/串行的行视为已序列化，不报重叠。
  (b) 交互计划任务隐藏窗口：schtasks /create 带 /it（交互会话）且
      /tr 调 powershell/pwsh 时，必须带 -WindowStyle Hidden，否则
      会在用户桌面弹可见窗口。wscript 隐藏启动器视为已隐藏。
  (c) diff 规模告警（2026-12-14 R77 试用）：输入为 unified diff 时统计
      改动行数与文件数，超阈值（>300 行或 >10 文件）警告，提示验收按
      逐行追溯抽查（每行改动须对应需求，无对应退回）。

用法：
  python3 dispatch_lint.py [--json] [--warnings-as-errors] [FILE ...]
默认 FILE 为 通道使用台账.md。
文件按内容分发检查：含台账表头（日期/任务/类型/通道）的跑 (a)；
含 schtasks 的跑 (b)；一个文件可同时命中两类。

输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无 error（本工具只有 warning，默认恒为 0）；
1 仅当 --warnings-as-errors 且有 warning；2 用法 / IO 错误。

纯标准库实现。标记与阈值均为本文件顶部常量，可直接调整。
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LEDGER = Path("dispatch-ledger.md")

# ---------------------------------------------------------------------------
# 标记与常量（可调整）
# ---------------------------------------------------------------------------

# 通道归一：命中任一关键词即归入该通道键
CHANNEL_KEYS = [
    ("gemini-9222", ["9222", "gemini"]),
    ("claude-9223", ["9223", "claude"]),
]
# 例外原因含这些词 = 已声明序列化，不报重叠
SERIAL_MARKERS = ["排队", "顺序", "独占", "串行", "已释放", "释放后"]
# 台账表头识别
LEDGER_HEADER_HINTS = ["日期", "任务", "类型", "通道"]

DATE_RE = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")
TIME_RANGE_RE = re.compile(
    r"(\d{1,2}):(\d{2})\s*(?:–|—|-|~|至|到)\s*(\d{1,2}):(\d{2})"
)
TIME_SINGLE_RE = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
SCHTASKS_CREATE_RE = re.compile(r"schtasks(?:\.exe)?\b[^\n]*?/create\b", re.IGNORECASE)
IT_TOKEN_RE = re.compile(r"(?<![\w-])/it(?![\w-])", re.IGNORECASE)
POWERSHELL_RE = re.compile(r"\b(?:powershell|pwsh)(?:\.exe)?\b", re.IGNORECASE)
HIDDEN_RE = re.compile(r"-WindowStyle\s+Hidden\b", re.IGNORECASE)
WSCRIPT_RE = re.compile(r"\bwscript(?:\.exe)?\b", re.IGNORECASE)


@dataclass
class Finding:
    file: str
    line: int
    rule: str
    severity: str  # "error" | "warning"
    message: str
    fix: str = ""  # 根因修复指引 (A8① 三段式); 空则 emit 按 RULE_FIX 补

# 规则 -> 根因修复指引 (A8①: 报错须写明改什么+根因修法)
RULE_FIX = {
    "dispatch-channel-overlap": "同一通道被两个在跑任务占用：后到任务排队或改走另一通道（Gemini/Claude 均衡）；通道单持有者纪律",
    "dispatch-channel-time-missing": "台账行缺时间戳：补派活时间；台账是通道占用裁决依据，缺时间无法判定重叠",
    "dispatch-interactive-task-visible": "交互任务未隐藏窗口：加 -WindowStyle Hidden；前台窗口会抢用户桌面与游戏焦点",
    "dispatch-diff-oversize": "diff 超规模阈值：验收逐行追溯抽查，无对应需求的改动退回；大改动先拆小再交",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



@dataclass
class LedgerRow:
    line: int
    date: str
    task: str
    channel_key: str
    channel_raw: str
    exception: str
    start: int | None  # 分钟数
    end: int | None


# ---------------------------------------------------------------------------
# 检查 (a)：通道台账并发
# ---------------------------------------------------------------------------


def _channel_key(raw: str) -> str:
    low = raw.lower()
    for key, hints in CHANNEL_KEYS:
        if any(h in low for h in hints):
            return key
    return raw.strip()


def _parse_times(cell_text: str) -> tuple[int | None, int | None]:
    m = TIME_RANGE_RE.search(cell_text)
    if m:
        start = int(m.group(1)) * 60 + int(m.group(2))
        end = int(m.group(3)) * 60 + int(m.group(4))
        if end < start:
            end = start  # 跨零点等异常区间退化为瞬时点，避免误报
        return start, end
    m = TIME_SINGLE_RE.search(cell_text)
    if m:
        t = int(m.group(1)) * 60 + int(m.group(2))
        return t, t
    return None, None


def parse_ledger_rows(lines: list[str]) -> list[LedgerRow]:
    rows: list[LedgerRow] = []
    in_table = False
    for idx, line in enumerate(lines, 1):
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(h in line for h in LEDGER_HEADER_HINTS) and "任务" in cells[1:2]:
            in_table = True
            continue
        if not in_table or len(cells) < 4:
            continue
        if set(cells[0]) <= set("-: "):  # 分隔行
            continue
        date_m = DATE_RE.search(cells[0])
        if not date_m:
            continue
        kind = cells[2]
        if "判断" not in kind:
            continue
        channel_raw = cells[3]
        exception = cells[4] if len(cells) > 4 else ""
        start, end = _parse_times(cells[0] + " " + cells[1])
        rows.append(
            LedgerRow(
                line=idx,
                date=date_m.group(0),
                task=cells[1],
                channel_key=_channel_key(channel_raw),
                channel_raw=channel_raw,
                exception=exception,
                start=start,
                end=end,
            )
        )
    return rows


def _is_serial(row: LedgerRow) -> bool:
    return any(m in row.exception for m in SERIAL_MARKERS)


def _overlaps(a: LedgerRow, b: LedgerRow) -> bool:
    if a.start is None or b.start is None:
        return False
    return a.start <= (b.end or b.start) and b.start <= (a.end or a.start)


def check_channel_concurrency(path: Path, findings: list[Finding]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not any(all(h in l for h in LEDGER_HEADER_HINTS) for l in lines):
        return
    rows = parse_ledger_rows(lines)
    groups: dict[tuple[str, str], list[LedgerRow]] = {}
    for row in rows:
        groups.setdefault((row.date, row.channel_key), []).append(row)
    for (date, key), group in sorted(groups.items()):
        if key not in {k for k, _ in CHANNEL_KEYS}:
            continue  # 单持有纪律只约束网页通道；本地子代理等通道可并行
        if len(group) < 2:
            continue
        timed = [r for r in group if r.start is not None]
        untimed = [r for r in group if r.start is None]
        for i in range(len(timed)):
            for j in range(i + 1, len(timed)):
                a, b = timed[i], timed[j]
                if _is_serial(a) or _is_serial(b):
                    continue
                if _overlaps(a, b):
                    findings.append(
                        Finding(
                            str(path), b.line, "dispatch-channel-overlap", "warning",
                            f"通道 {key} 同日判断类派活时间重叠：第 {a.line} 行"
                            f"「{a.task}」与本行「{b.task}」时刻区间相交，"
                            "同一网页通道同时只许一个子代理持有（串行请在例外原因写明排队/独占）",
                        )
                    )
        if untimed and len(group) >= 2:
            first = untimed[0]
            findings.append(
                Finding(
                    str(path), first.line, "dispatch-channel-time-missing", "warning",
                    f"通道 {key} 在 {date} 有 {len(group)} 条判断类派活，其中 "
                    f"{len(untimed)} 条无时刻，无法判定是否并发持有同一通道；"
                    "请在台账日期列补 HH:MM–HH:MM 区间后复核",
                )
            )


# ---------------------------------------------------------------------------
# 检查 (b)：交互计划任务隐藏窗口
# ---------------------------------------------------------------------------


def _logical_lines(lines: list[str]) -> list[tuple[int, str]]:
    """把续行（行尾 ` 或 \\）与下一行拼成逻辑行，返回 (起始行号, 文本)。"""
    out: list[tuple[int, str]] = []
    buf = ""
    start = 1
    for idx, line in enumerate(lines, 1):
        if not buf:
            start = idx
        stripped = line.rstrip()
        if stripped.endswith("`") or stripped.endswith("\\"):
            buf += stripped[:-1] + " "
            continue
        buf += line
        out.append((start, buf))
        buf = ""
    if buf:
        out.append((start, buf))
    return out


def check_interactive_tasks(path: Path, findings: list[Finding]) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for lineno, text in _logical_lines(lines):
        if not SCHTASKS_CREATE_RE.search(text):
            continue
        if not IT_TOKEN_RE.search(text):
            continue
        if WSCRIPT_RE.search(text):
            continue  # wscript 隐藏启动器视为已隐藏
        if not POWERSHELL_RE.search(text):
            continue  # 非 PowerShell 交互任务不在本检查范围
        if HIDDEN_RE.search(text):
            continue
        findings.append(
            Finding(
                str(path), lineno, "dispatch-interactive-task-visible", "warning",
                "交互计划任务（schtasks /create /it）调 PowerShell 未带 "
                "-WindowStyle Hidden，会在用户桌面弹可见窗口；"
                "请加 -WindowStyle Hidden 或改走 wscript 隐藏启动器",
            )
        )


# ---------------------------------------------------------------------------
# 检查 (c)：diff 规模告警（R77 试用）
# ---------------------------------------------------------------------------

DIFF_MAX_CHANGED_LINES = 300
DIFF_MAX_FILES = 10
_DIFF_GIT_RE = re.compile(r"^diff --git ", re.MULTILINE)
_DIFF_PLUS_FILE_RE = re.compile(r"^\+\+\+ ", re.MULTILINE)


def check_diff_scope(path: Path, findings: list[Finding]) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    files = len(_DIFF_GIT_RE.findall(text)) or len(
        _DIFF_PLUS_FILE_RE.findall(text)
    )
    if not files:
        return  # 非 diff 输入不查
    changed = sum(
        1
        for line in text.splitlines()
        if (line.startswith("+") and not line.startswith("+++"))
        or (line.startswith("-") and not line.startswith("---"))
    )
    if changed <= DIFF_MAX_CHANGED_LINES and files <= DIFF_MAX_FILES:
        return
    findings.append(
        Finding(
            str(path), 1, "dispatch-diff-oversize", "warning",
            f"diff 规模超阈值：{files} 文件、{changed} 改动行"
            f"（阈值 {DIFF_MAX_FILES} 文件 / {DIFF_MAX_CHANGED_LINES} 行）；"
            "验收须逐行追溯抽查，每行改动对应到需求/简报目标，"
            "无对应需求的改动退回（R77 试用）",
        )
    )


# ---------------------------------------------------------------------------
# 主检查
# ---------------------------------------------------------------------------


def run_checks(paths: list[Path]) -> list[Finding]:
    findings: list[Finding] = []
    for path in paths:
        check_channel_concurrency(path, findings)
        check_interactive_tasks(path, findings)
        check_diff_scope(path, findings)
    findings.sort(key=lambda f: (f.file, f.line, f.rule))
    return findings


def emit(findings: list[Finding], as_json: bool) -> tuple[int, int]:
    errors = sum(1 for f in findings if f.severity == "error")
    warnings = sum(1 for f in findings if f.severity == "warning")
    if as_json:
        payload = {
            "findings": [
                {
                    "file": f.file,
                    "line": f.line,
                    "rule": f.rule,
                    "severity": f.severity,
                    "message": f.message,
                    "fix": _fix_of(f),
                }
                for f in findings
            ],
            "errors": errors,
            "warnings": warnings,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for f in findings:
            msg = f"[warning] {f.message}" if f.severity == "warning" else f.message
            fix = _fix_of(f)
            suffix = f" → 修复：{fix}" if fix else ""
            print(f"{f.file}:{f.line}:{f.rule}:{msg}{suffix}")
    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="派活纪律机检：通道台账并发 / 交互计划任务隐藏窗口（全部警告级）。"
    )
    parser.add_argument(
        "files", nargs="*", help=f"待查文件（默认 {DEFAULT_LEDGER}）"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1",
    )
    args = parser.parse_args(argv)

    paths = [Path(p).expanduser() for p in args.files] or [DEFAULT_LEDGER]
    io_error = False
    for p in paths:
        if not p.is_file():
            print(f"error: file not found: {p}", file=sys.stderr)
            io_error = True
    if io_error:
        return 2

    findings = run_checks(paths)
    errors, warnings = emit(findings, args.json)
    if errors or (args.warnings_as_errors and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
