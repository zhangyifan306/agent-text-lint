#!/usr/bin/env python3
"""ledger_check.py — 宣言与指摘台账检查。

解析台账 Markdown 表格（默认 宣言与指摘台账.md），查三类问题：
  (1) 状态含「闭」的宣言行：落点须含文件路径且文件存在；
  (2) 指摘行处置：须含判断点 / 触发点 / 下次验证三字段
      （专列非空，或处置文本中检出对应关键词；已闭缺字段报错，未闭缺字段警告）；
  (3) 台账 ↔ MEMORY 双写：台账行内容与 MEMORY.md 条目归一化后
      difflib 相似度 > 0.85 且两侧长度均 > 40 字时报警（台账只留状态与指针，结论归 MEMORY）。

用法：
  python3 ledger_check.py [--json] [--warnings-as-errors] [--memory PATH] [LEDGER]

输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无 error；1 有 error；2 用法 / IO 错误。

纯标准库实现。
"""

import argparse
import difflib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_LEDGER = Path("ledger.md")
DEFAULT_MEMORY = Path("MEMORY.md")

# 双写检测阈值
DOUBLE_WRITE_RATIO = 0.85
DOUBLE_WRITE_MIN_LEN = 40

EMPTY_VALUES = {"", "—", "-", "–", "无", "暂无", "N/A", "n/a"}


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
    "ledger-critique-incomplete": "异见评审台账行不完整：补复审者、结论、处置三字段",
    "ledger-decl-missing-path": "声明行缺路径：补文件路径指针；无路径声明无法机检",
    "ledger-decl-nonfile-target": "声明指向非文件目标：改指具体文件或删除该声明",
    "ledger-decl-path-not-found": "路径不存在：核对落盘状态，先落盘再登记；路径写错则修正",
    "ledger-decl-path-partial": "路径部分命中（目录在、文件不在）：补齐文件或修正到实际文件",
    "ledger-double-write": "同一事项双写两处台账：保留权威一处，另一处改指针引用",
    "ledger-no-tables": "台账缺表格结构：按台账模板补表头行",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



# ---------------------------------------------------------------------------
# Markdown 表格解析
# ---------------------------------------------------------------------------


def split_row(line: str) -> list[str]:
    s = line.strip().replace("\\|", "\x00")
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.replace("\x00", "|").strip() for c in s.split("|")]


def is_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells)


def parse_tables(lines: list[str]) -> list[tuple[str, list[str], list[tuple[int, list[str]]]]]:
    """返回 [(章节标题, 表头, [(行号, 单元格列表), ...]), ...]。"""
    tables: list[tuple[str, list[str], list[tuple[int, list[str]]]]] = []
    section = ""
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        m = re.match(r"^#{1,6}\s+(.*)$", line)
        if m:
            section = m.group(1).strip()
            i += 1
            continue
        if (
            line.strip().startswith("|")
            and i + 1 < n
            and lines[i + 1].strip().startswith("|")
            and is_separator_row(split_row(lines[i + 1]))
        ):
            header = split_row(line)
            rows: list[tuple[int, list[str]]] = []
            j = i + 2
            while j < n and lines[j].strip().startswith("|"):
                rows.append((j + 1, split_row(lines[j])))
                j += 1
            tables.append((section, header, rows))
            i = j
            continue
        i += 1
    return tables


def col_index(header: list[str], *names: str) -> int | None:
    for idx, h in enumerate(header):
        for name in names:
            if name in h:
                return idx
    return None


def cell(cells: list[str], idx: int | None) -> str:
    if idx is None or idx >= len(cells):
        return ""
    return cells[idx].strip()


def is_placeholder_row(cells: list[str]) -> bool:
    if not "".join(cells).strip():
        return True
    return any(c.startswith("（暂无") or c.startswith("(暂无") for c in cells)


# ---------------------------------------------------------------------------
# 规则 (1)：已闭宣言的落点
# ---------------------------------------------------------------------------

_FILE_EXTS = (
    r"(?:md|markdown|py|js|ts|tsx|jsx|json|zip|txt|pdf|docx|xlsx|pptx"
    r"|sh|ps1|ya?ml|toml|csv|png|jpe?g|html?|log)"
)
_PATH_PATTERNS = [
    re.compile(r"~[^\s，。；;、：:）)】\"'`<>|]+"),  # ~/... 家目录路径
    re.compile(r"/[\w\-./\u4e00-\u9fff]+"),  # /绝对/路径
    re.compile(r"[\w\-.\u4e00-\u9fff]+(?:/[\w\-.\u4e00-\u9fff]+)+"),  # 相对/路径
    re.compile(r"[\w\-.\u4e00-\u9fff]+\." + _FILE_EXTS + r"\b"),  # 裸文件名
]
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_CRON_RE = re.compile(r"cron\s+([\w\-]+)")
_TRAILING_JUNK = "。；;，,、：:）)】》\"'`."


def _looks_like_path(text: str) -> bool:
    return "/" in text or bool(re.search(r"\." + _FILE_EXTS + r"\b", text))


def extract_path_candidates(target: str) -> list[str]:
    found: list[str] = []
    for m in _BACKTICK_RE.finditer(target):
        inner = m.group(1).strip().rstrip(_TRAILING_JUNK)
        if inner and _looks_like_path(inner):
            found.append(inner)
    for pattern in _PATH_PATTERNS:
        for m in pattern.finditer(target):
            cand = m.group(0).strip().rstrip(_TRAILING_JUNK)
            if cand and cand not in ("/", "~"):
                found.append(cand)
    # 去重并去掉被更长候选包含的短候选（如 ~/a/b.md 包含 /a/b.md 与 b.md）
    unique = sorted(set(found), key=len, reverse=True)
    kept: list[str] = []
    for cand in unique:
        if not any(cand in longer for longer in kept):
            kept.append(cand)
    return kept


def resolve_candidate(cand: str, ledger_path: Path) -> bool:
    p = Path(cand).expanduser()
    if p.is_absolute():
        return p.exists()
    bases = [
        ledger_path.parent,
        Path.home() / "workspace",
        Path.home() / "workspace" / "your_files",
        Path.home(),
    ]
    return any((base / p).exists() for base in bases)


def check_declarations(
    header: list[str],
    rows: list[tuple[int, list[str]]],
    ledger_path: Path,
    findings: list[Finding],
) -> None:
    i_decl = col_index(header, "宣言")
    i_target = col_index(header, "落点")
    i_status = col_index(header, "状态")
    for lineno, cells in rows:
        if is_placeholder_row(cells):
            continue
        status = cell(cells, i_status)
        if "闭" not in status:
            continue
        decl = cell(cells, i_decl)
        target = cell(cells, i_target)
        if target in EMPTY_VALUES:
            findings.append(
                Finding(
                    str(ledger_path),
                    lineno,
                    "ledger-decl-missing-path",
                    "error",
                    f"已闭宣言无落点：{decl[:40]}",
                )
            )
            continue
        candidates = extract_path_candidates(target)
        self_ref = "本台账" in target
        cron_m = _CRON_RE.search(target)
        if not candidates and not self_ref and not cron_m:
            findings.append(
                Finding(
                    str(ledger_path),
                    lineno,
                    "ledger-decl-missing-path",
                    "error",
                    f"已闭宣言落点未含可识别的文件路径：{target[:60]}",
                )
            )
            continue
        resolved = [c for c in candidates if resolve_candidate(c, ledger_path)]
        unresolved = [c for c in candidates if c not in resolved]
        has_resolved = bool(resolved) or self_ref
        if not has_resolved:
            if cron_m and not candidates:
                findings.append(
                    Finding(
                        str(ledger_path),
                        lineno,
                        "ledger-decl-nonfile-target",
                        "warning",
                        f"已闭宣言落点为非文件形式（cron {cron_m.group(1)}），无法核验存在性",
                    )
                )
            else:
                findings.append(
                    Finding(
                        str(ledger_path),
                        lineno,
                        "ledger-decl-path-not-found",
                        "error",
                        "已闭宣言落点路径不存在："
                        + "、".join(candidates)
                        + f"（宣言：{decl[:30]}）",
                    )
                )
        elif unresolved:
            findings.append(
                Finding(
                    str(ledger_path),
                    lineno,
                    "ledger-decl-path-partial",
                    "warning",
                    "已闭宣言部分落点路径未解析到现有文件："
                    + "、".join(unresolved),
                )
            )


# ---------------------------------------------------------------------------
# 规则 (2)：指摘处置三字段
# ---------------------------------------------------------------------------

# (字段名, 专列表头关键词, 处置文本关键词)
CRITIQUE_FIELDS = [
    ("判断点", ("判断点",), ("判断点", "判断点の名前", "判断点名")),
    ("触发点", ("触发",), ("触发", "発火点", "触发点")),
    ("下次验证", ("下次验证", "验证"), ("下次验证", "下次核查", "验证机会", "次に測る")),
]


def check_critiques(
    header: list[str],
    rows: list[tuple[int, list[str]]],
    ledger_path: Path,
    findings: list[Finding],
) -> None:
    i_crit = col_index(header, "指摘")
    i_disp = col_index(header, "处置")
    i_status = col_index(header, "状态")
    field_cols = [
        (label, col_index(header, *colnames), keywords)
        for label, colnames, keywords in CRITIQUE_FIELDS
    ]
    for lineno, cells in rows:
        if is_placeholder_row(cells):
            continue
        crit = cell(cells, i_crit)
        if not crit:
            continue
        disp = cell(cells, i_disp)
        status = cell(cells, i_status)
        missing: list[str] = []
        for label, ci, keywords in field_cols:
            dedicated = cell(cells, ci)
            present = (dedicated not in EMPTY_VALUES) or any(
                k in disp for k in keywords
            )
            if not present:
                missing.append(label)
        if missing:
            severity = "error" if "闭" in status else "warning"
            findings.append(
                Finding(
                    str(ledger_path),
                    lineno,
                    "ledger-critique-incomplete",
                    severity,
                    "指摘处置缺字段："
                    + "、".join(missing)
                    + "（须含判断点 / 触发点 / 下次验证三字段）",
                )
            )


# ---------------------------------------------------------------------------
# 规则 (3)：台账 ↔ MEMORY 双写
# ---------------------------------------------------------------------------


def normalize_text(s: str) -> str:
    """归一化：去掉空白、标点与下划线，转小写。"""
    return re.sub(r"[\s\W_]+", "", s, flags=re.UNICODE).lower()


def parse_memory_entries(lines: list[str]) -> list[tuple[int, str]]:
    """把 MEMORY.md 切成条目：以「- 」开头的项目符号为一条，续行并入。"""
    entries: list[tuple[int, str]] = []
    buf: str | None = None
    start = 0

    def flush() -> None:
        nonlocal buf
        if buf is not None:
            entries.append((start, buf))
            buf = None

    for idx, line in enumerate(lines, 1):
        if re.match(r"^#{1,6}\s", line):
            flush()
            continue
        if line.startswith("- "):
            flush()
            buf = line[2:].strip()
            start = idx
            continue
        if buf is not None and line.strip():
            buf += " " + line.strip()
    flush()
    return entries


def check_double_write(
    ledger_texts: list[tuple[int, str]],
    memory_entries: list[tuple[int, str]],
    ledger_path: Path,
    memory_path: Path,
    findings: list[Finding],
) -> None:
    mem_norm = [(ln, normalize_text(t)) for ln, t in memory_entries]
    for lineno, text in ledger_texts:
        a = normalize_text(text)
        if len(a) <= DOUBLE_WRITE_MIN_LEN:
            continue
        for mln, b in mem_norm:
            if len(b) <= DOUBLE_WRITE_MIN_LEN:
                continue
            # 相似度上界预筛：2*min/(a+b) 不超过阈值时不可能超阈
            if 2 * min(len(a), len(b)) / (len(a) + len(b)) <= DOUBLE_WRITE_RATIO:
                continue
            ratio = difflib.SequenceMatcher(None, a, b).ratio()
            if ratio > DOUBLE_WRITE_RATIO:
                findings.append(
                    Finding(
                        str(ledger_path),
                        lineno,
                        "ledger-double-write",
                        "error",
                        f"与 {memory_path}:{mln} 条目高度相似（ratio={ratio:.2f}），"
                        "疑似双写：台账只留状态与指针，结论归 MEMORY",
                    )
                )
                break


# ---------------------------------------------------------------------------
# 主检查
# ---------------------------------------------------------------------------


def check_ledger(ledger_path: Path, memory_path: Path) -> list[Finding]:
    findings: list[Finding] = []
    lines = ledger_path.read_text(encoding="utf-8", errors="replace").splitlines()
    tables = parse_tables(lines)

    decl_table = None
    crit_table = None
    for _section, header, rows in tables:
        if col_index(header, "宣言") is not None and col_index(header, "落点") is not None:
            decl_table = (header, rows)
        if col_index(header, "指摘") is not None and col_index(header, "处置") is not None:
            crit_table = (header, rows)

    ledger_texts: list[tuple[int, str]] = []
    if decl_table is None:
        findings.append(
            Finding(
                str(ledger_path),
                1,
                "ledger-no-tables",
                "error",
                "未找到宣言表（表头须含「宣言」与「落点文件」）",
            )
        )
    else:
        header, rows = decl_table
        check_declarations(header, rows, ledger_path, findings)
        i_decl = col_index(header, "宣言")
        for lineno, cells in rows:
            if not is_placeholder_row(cells):
                ledger_texts.append((lineno, cell(cells, i_decl)))

    if crit_table is None:
        findings.append(
            Finding(
                str(ledger_path),
                1,
                "ledger-no-tables",
                "error",
                "未找到指摘表（表头须含「指摘」与「处置」）",
            )
        )
    else:
        header, rows = crit_table
        check_critiques(header, rows, ledger_path, findings)
        i_crit = col_index(header, "指摘")
        for lineno, cells in rows:
            if not is_placeholder_row(cells):
                ledger_texts.append((lineno, cell(cells, i_crit)))

    memory_lines = memory_path.read_text(encoding="utf-8", errors="replace").splitlines()
    memory_entries = parse_memory_entries(memory_lines)
    check_double_write(ledger_texts, memory_entries, ledger_path, memory_path, findings)

    findings.sort(key=lambda f: (f.line, f.rule))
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
        description="宣言与指摘台账检查：已闭落点 / 指摘三字段 / 台账↔MEMORY 双写。"
    )
    parser.add_argument(
        "ledger",
        nargs="?",
        default=str(DEFAULT_LEDGER),
        help=f"台账文件（默认 {DEFAULT_LEDGER}）",
    )
    parser.add_argument(
        "--memory",
        default=str(DEFAULT_MEMORY),
        help=f"MEMORY.md 路径（默认 {DEFAULT_MEMORY}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1",
    )
    args = parser.parse_args(argv)

    ledger_path = Path(args.ledger).expanduser()
    memory_path = Path(args.memory).expanduser()
    io_error = False
    if not ledger_path.is_file():
        print(f"error: ledger file not found: {ledger_path}", file=sys.stderr)
        io_error = True
    if not memory_path.is_file():
        print(f"error: memory file not found: {memory_path}", file=sys.stderr)
        io_error = True
    if io_error:
        return 2

    findings = check_ledger(ledger_path, memory_path)
    errors, warnings = emit(findings, args.json)
    if errors or (args.warnings_as_errors and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
