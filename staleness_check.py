#!/usr/bin/env python3
"""staleness_check.py — 新鲜度与同主题取代检查（全部警告级，不阻断）。

查五类问题：
  (1) STATUS 类文件页首日期落后于台账最新日期 > 1 天；
  (2) memory/scenes/ 任一文件仍为模板空壳（< 1KB 且含模板示例标记）；
  (3) MEMORY.md 超 30KB 预算；
  (4) MEMORY.md「上次整理」日期距今 > 7 天（或缺失/无日期）；
  (5) 同主题取代：退役口径词（词表见 retired_terms.json，可配置）出现
      在非历史/非已取代语境中。扫描范围：MEMORY.md、scenes/、
      goals/*/GOAL.md、STATUS 类文件与台账（现行状态文件）。

用法：
  python3 staleness_check.py [--json] [--warnings-as-errors]
      [--ledger PATH] [--memory PATH] [--scenes-dir PATH]
      [--goals-dir PATH]
      [--today YYYY-MM-DD] [--retired-config PATH] [STATUS_FILE ...]

默认：STATUS_FILE 为 STATUS.md，
台账为 台账.md，MEMORY 为 MEMORY.md，
scenes 为 memory/scenes/，goals 为 goals/（不存在则跳过）。

输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无 error（本工具只有 warning，默认恒为 0）；
1 仅当 --warnings-as-errors 且有 warning；2 用法 / IO 错误。

纯标准库实现。阈值与标记均为本文件顶部常量，可直接调整。
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

DEFAULT_STATUS = Path("STATUS.md")
DEFAULT_LEDGER = Path("ledger.md")
DEFAULT_MEMORY = Path("MEMORY.md")
DEFAULT_SCENES_DIR = Path("memory/scenes")
DEFAULT_GOALS_DIR = Path("goals")
DEFAULT_RETIRED_CONFIG = Path(__file__).resolve().parent / "retired_terms.json"

# ---------------------------------------------------------------------------
# 阈值与标记（可调整）
# ---------------------------------------------------------------------------

STATUS_LAG_DAYS = 1  # STATUS 页首日期落后于台账最新日期超过此天数报警
STATUS_HEAD_LINES = 10  # STATUS 日期只在页首这些行内找
SCENES_SHELL_MAX_BYTES = 1024  # scenes 文件小于此字节数且含示例标记视为模板空壳
SCENES_TEMPLATE_MARKERS = ["例子：", "例子:", "示例：", "示例:", "（示例", "【示例】"]
MEMORY_SIZE_BUDGET_BYTES = 30 * 1024  # MEMORY.md 预算 30KB
MEMORY_TIDY_MAX_DAYS = 7  # 「上次整理」距今超过此天数报警

DATE_RE = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")
# 台账日期取表格首列（| YYYY-MM-DD | ...），正文里的未来日期（如免费期至）不算台账最新日期
LEDGER_TABLE_DATE_RE = re.compile(r"^\|\s*(20\d{2})-(\d{2})-(\d{2})", re.MULTILINE)

# 退役词表缺省值（retired_terms.json 缺失时用；正常走配置文件）
DEFAULT_RETIRED_TERMS = [
    {"term": "7.77", "pattern": r"(?<![0-9A-Za-z.])7\.77(?![0-9A-Za-z])"},
    {"term": "6.66", "pattern": r"(?<![0-9A-Za-z.])6\.66(?![0-9A-Za-z])"},
    {"term": "bonus-x +10", "pattern": r"(?i)bonus-x[^。\n]{0,30}\+10|bonus[^。\n]{0,30}\+10"},
    {
        "term": "Vendor 注册进行中",
        "pattern": r"(?i)vendor[^。\n]{0,30}注册进行中|注册进行中[^。\n]{0,30}vendor|Vendor[^。\n]{0,30}注册进行中",
        "exempt_markers": ["工单", "123456"],
    },
    {
        "term": "域名注册进行中",
        "pattern": r"域名[^。\n]{0,20}注册进行中|注册进行中[^。\n]{0,20}域名",
        "exempt_markers": ["已放弃", "放弃"],
    },
    {"term": "免费额度优先", "pattern": r"免费额度优先"},
]
DEFAULT_CONTEXT_MARKERS = [
    "已取代", "取代", "退休", "已退休", "旧口径", "原口径",
    "pre-fix", "修复前", "历史", "更正", "corrected", "retired", "superseded",
]
DEFAULT_CONTEXT_WINDOW = 3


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
    "staleness-ledger-nodate": "台账行缺日期：补 YYYY-MM-DD；无日期行无法判过期",
    "staleness-memory-size": "记忆文件超尺寸：跑 memory-curator 归类压缩，先归类再删冗余",
    "staleness-memory-tidy-nodate": "记忆整理记录缺日期：补整理日期",
    "staleness-memory-tidy-stale": "记忆整理已过期：执行 memory-curator 整理（7 天周期）",
    "staleness-scenes-shell": "scenes 文件为空壳：补内容，或删除空壳并同步更新路由表",
    "staleness-status-lag": "STATUS 与实际进度脱节：按最近落盘产物更新状态行",
    "staleness-status-nodate": "STATUS 行缺日期：补日期戳",
    "staleness-superseded-term": "使用了已被取代的术语或口径：换现行术语；旧术语只许在明确标注的历史语境出现",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



# ---------------------------------------------------------------------------
# 日期解析
# ---------------------------------------------------------------------------


def _to_date(m: re.Match) -> date | None:
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def first_date_in_lines(lines: list[str], limit: int) -> date | None:
    for line in lines[:limit]:
        m = DATE_RE.search(line)
        if m:
            d = _to_date(m)
            if d is not None:
                return d
    return None


def ledger_latest_date(text: str, today: date) -> date | None:
    """台账最新日期：优先表格首列日期的最大值；无表格行时退回全文日期（不晚于今天）。"""
    table_dates = [d for m in LEDGER_TABLE_DATE_RE.finditer(text) if (d := _to_date(m))]
    if table_dates:
        return max(table_dates)
    all_dates = [
        d for m in DATE_RE.finditer(text) if (d := _to_date(m)) and d <= today
    ]
    return max(all_dates) if all_dates else None


# ---------------------------------------------------------------------------
# 检查 (1)：STATUS 落后于台账
# ---------------------------------------------------------------------------


def check_status_lag(
    status_path: Path, ledger_date: date | None, findings: list[Finding]
) -> None:
    lines = status_path.read_text(encoding="utf-8", errors="replace").splitlines()
    status_date = first_date_in_lines(lines, STATUS_HEAD_LINES)
    if status_date is None:
        findings.append(
            Finding(
                str(status_path), 1, "staleness-status-nodate", "warning",
                f"STATUS 页首 {STATUS_HEAD_LINES} 行内未找到日期，无法核新鲜度",
            )
        )
        return
    if ledger_date is None:
        return  # 台账无日期已在台账侧报警，此处不重复
    lag = (ledger_date - status_date).days
    if lag > STATUS_LAG_DAYS:
        findings.append(
            Finding(
                str(status_path), 1, "staleness-status-lag", "warning",
                f"STATUS 页首日期 {status_date.isoformat()} 落后于台账最新日期 "
                f"{ledger_date.isoformat()} 共 {lag} 天（阈值 {STATUS_LAG_DAYS} 天），状态板可能未刷新",
            )
        )


# ---------------------------------------------------------------------------
# 检查 (2)：scenes 模板空壳
# ---------------------------------------------------------------------------


def check_scenes_shells(scenes_dir: Path, findings: list[Finding]) -> None:
    for path in sorted(scenes_dir.glob("*.md")):
        size = path.stat().st_size
        if size >= SCENES_SHELL_MAX_BYTES:
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, line in enumerate(lines, 1):
            marker = next((m for m in SCENES_TEMPLATE_MARKERS if m in line), None)
            if marker is not None:
                findings.append(
                    Finding(
                        str(path), idx, "staleness-scenes-shell", "warning",
                        f"scenes 文件仅 {size} 字节且含模板示例标记「{marker}」，"
                        "疑似未填充的模板空壳（整理时应写入真实条目并删示例）",
                    )
                )
                break


# ---------------------------------------------------------------------------
# 检查 (3)(4)：MEMORY 体积预算与整理日期
# ---------------------------------------------------------------------------


def check_memory(memory_path: Path, today: date, findings: list[Finding]) -> None:
    size = memory_path.stat().st_size
    if size > MEMORY_SIZE_BUDGET_BYTES:
        findings.append(
            Finding(
                str(memory_path), 1, "staleness-memory-size", "warning",
                f"MEMORY.md 为 {size} 字节，超 {MEMORY_SIZE_BUDGET_BYTES} 字节（30KB）预算，"
                "应把细节下沉到 memory/scenes/ 各大类",
            )
        )
    lines = memory_path.read_text(encoding="utf-8", errors="replace").splitlines()
    tidy_line = next((i for i, l in enumerate(lines, 1) if "上次整理" in l), None)
    if tidy_line is None:
        findings.append(
            Finding(
                str(memory_path), 1, "staleness-memory-tidy-nodate", "warning",
                "MEMORY.md 未找到「上次整理」行，无法核整理新鲜度",
            )
        )
        return
    m = DATE_RE.search(lines[tidy_line - 1])
    tidy_date = _to_date(m) if m else None
    if tidy_date is None:
        findings.append(
            Finding(
                str(memory_path), tidy_line, "staleness-memory-tidy-nodate", "warning",
                "「上次整理」行未含可解析日期（YYYY-MM-DD），无法核整理新鲜度",
            )
        )
        return
    age = (today - tidy_date).days
    if age > MEMORY_TIDY_MAX_DAYS:
        findings.append(
            Finding(
                str(memory_path), tidy_line, "staleness-memory-tidy-stale", "warning",
                f"「上次整理」为 {tidy_date.isoformat()}，距今 {age} 天"
                f"（阈值 {MEMORY_TIDY_MAX_DAYS} 天），应执行定期整理",
            )
        )


# ---------------------------------------------------------------------------
# 检查 (5)：同主题取代（退役口径词出现在非历史/非已取代语境）
# ---------------------------------------------------------------------------


def load_retired_config(
    config_path: Path,
) -> tuple[list[tuple[re.Pattern, str, list[str]]], list[str], int]:
    terms = DEFAULT_RETIRED_TERMS
    markers = DEFAULT_CONTEXT_MARKERS
    window = DEFAULT_CONTEXT_WINDOW
    if config_path.is_file():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        terms = data.get("terms", terms)
        markers = data.get("context_markers", markers)
        window = int(data.get("context_window", window))
    patterns = [
        (
            re.compile(t["pattern"]),
            t["term"],
            [m.lower() for m in t.get("exempt_markers", [])],
        )
        for t in terms
    ]
    return patterns, [m.lower() for m in markers], window


def check_superseded_terms(
    path: Path,
    patterns: list[tuple[re.Pattern, str, list[str]]],
    markers: list[str],
    window: int,
    findings: list[Finding],
) -> None:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for idx, line in enumerate(lines, 1):
        hits = [
            (label, m.group(0), exempt)
            for pattern, label, exempt in patterns
            for m in pattern.finditer(line)
        ]
        if not hits:
            continue
        lo = max(0, idx - 1 - window)
        hi = min(len(lines), idx + window)
        context = "\n".join(lines[lo:hi]).lower()
        if any(marker in context for marker in markers):
            continue
        seen: set[str] = set()
        for label, matched, exempt in hits:
            if label in seen:
                continue
            # 词条专属豁免语境（如 Vendor 注册进行中 在工单语境下不算退役残留）
            if exempt and any(marker in context for marker in exempt):
                continue
            seen.add(label)
            findings.append(
                Finding(
                    str(path), idx, "staleness-superseded-term", "warning",
                    f"退役口径「{matched}」出现在非历史/非已取代语境"
                    f"（行内或邻近 {window} 行无 已取代/退休/旧口径/历史 等标记），"
                    "疑似同主题旧口径未被取代标记覆盖",
                )
            )


# ---------------------------------------------------------------------------
# 主检查
# ---------------------------------------------------------------------------


def run_checks(
    status_paths: list[Path],
    ledger_path: Path,
    memory_path: Path,
    scenes_dir: Path,
    retired_config: Path,
    today: date,
    goals_dir: Path | None = None,
) -> list[Finding]:
    findings: list[Finding] = []

    ledger_text = ledger_path.read_text(encoding="utf-8", errors="replace")
    ledger_date = ledger_latest_date(ledger_text, today)
    if ledger_date is None:
        findings.append(
            Finding(
                str(ledger_path), 1, "staleness-ledger-nodate", "warning",
                "台账未找到可解析日期，STATUS 新鲜度无法核",
            )
        )
    for status_path in status_paths:
        check_status_lag(status_path, ledger_date, findings)

    check_scenes_shells(scenes_dir, findings)
    check_memory(memory_path, today, findings)

    patterns, markers, window = load_retired_config(retired_config)
    check_superseded_terms(memory_path, patterns, markers, window, findings)
    for path in sorted(scenes_dir.glob("*.md")):
        check_superseded_terms(path, patterns, markers, window, findings)
    # 现行状态文件同扫：STATUS 类文件与台账（退役口径残留在状态面同样误导）
    for path in status_paths:
        check_superseded_terms(path, patterns, markers, window, findings)
    check_superseded_terms(ledger_path, patterns, markers, window, findings)
    # goals/*/GOAL.md：目标状态文件（目录不存在则跳过，不作 IO 错误）
    if goals_dir is not None and goals_dir.is_dir():
        for path in sorted(goals_dir.glob("*/GOAL.md")):
            check_superseded_terms(path, patterns, markers, window, findings)

    findings.sort(key=lambda f: (f.file, f.line, f.rule))
    return findings


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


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
        description="新鲜度与同主题取代检查：STATUS 落后 / scenes 空壳 / "
        "MEMORY 预算与整理日期 / 退役口径（全部警告级）。"
    )
    parser.add_argument(
        "status_files", nargs="*", help=f"STATUS 类文件（默认 {DEFAULT_STATUS}）"
    )
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="台账文件")
    parser.add_argument("--memory", default=str(DEFAULT_MEMORY), help="MEMORY.md 路径")
    parser.add_argument(
        "--scenes-dir", default=str(DEFAULT_SCENES_DIR), help="memory/scenes 目录"
    )
    parser.add_argument(
        "--goals-dir",
        default=str(DEFAULT_GOALS_DIR),
        help="goals 目录（扫描其 */GOAL.md 的退役口径；不存在则跳过）",
    )
    parser.add_argument(
        "--retired-config",
        default=str(DEFAULT_RETIRED_CONFIG),
        help="退役词表配置文件（JSON，缺失时用内置缺省）",
    )
    parser.add_argument(
        "--today", default=None, help="以此日期为「今天」（YYYY-MM-DD，测试用）"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1",
    )
    args = parser.parse_args(argv)

    if args.today:
        m = DATE_RE.fullmatch(args.today.strip())
        today = _to_date(m) if m else None
        if today is None:
            print(f"error: invalid --today: {args.today}", file=sys.stderr)
            return 2
    else:
        today = date.today()

    status_paths = [Path(p).expanduser() for p in args.status_files] or [DEFAULT_STATUS]
    ledger_path = Path(args.ledger).expanduser()
    memory_path = Path(args.memory).expanduser()
    scenes_dir = Path(args.scenes_dir).expanduser()
    goals_dir = Path(args.goals_dir).expanduser()
    retired_config = Path(args.retired_config).expanduser()

    io_error = False
    for p in status_paths:
        if not p.is_file():
            print(f"error: status file not found: {p}", file=sys.stderr)
            io_error = True
    if not ledger_path.is_file():
        print(f"error: ledger file not found: {ledger_path}", file=sys.stderr)
        io_error = True
    if not memory_path.is_file():
        print(f"error: memory file not found: {memory_path}", file=sys.stderr)
        io_error = True
    if not scenes_dir.is_dir():
        print(f"error: scenes dir not found: {scenes_dir}", file=sys.stderr)
        io_error = True
    if io_error:
        return 2

    try:
        findings = run_checks(
            status_paths, ledger_path, memory_path, scenes_dir, retired_config,
            today, goals_dir,
        )
    except (json.JSONDecodeError, re.error, KeyError) as exc:
        print(f"error: retired config invalid: {exc}", file=sys.stderr)
        return 2

    errors, warnings = emit(findings, args.json)
    if errors or (args.warnings_as_errors and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
