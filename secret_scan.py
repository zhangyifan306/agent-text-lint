#!/usr/bin/env python3
"""secret_scan.py — 文本密钥形态扫描。

命中以下形态即报错，输出时一律脱敏（只显示前 4 字符 + ***）：
  - 凭据赋值：(api[_-]?key|token|secret|password|passwd) [: =] '值'（值长 ≥8）；
    另含无引号赋值（值长 ≥12 且字母数字混合）；
  - OpenAI 式密钥：sk-[A-Za-z0-9_-]{20,}（含 sk-proj- 形式）；
  - GitHub 令牌：ghp_[A-Za-z0-9]{20,}、github_pat_[A-Za-z0-9_]{20,}；
  - AWS 访问键：AKIA[0-9A-Z]{16}；
  - 私钥头：-----BEGIN ... PRIVATE KEY-----；
  - 长随机串：[A-Za-z0-9+/]{40,} 且含大小写字母与数字混合。

明显占位值（your-...、example、xxxx、<...> 等）与环境变量引用不报。
同一处命中多个形态时只报一条（具体形态优先，其次赋值形态，最后长随机串）。

用法：
  python3 secret_scan.py [--json] [--warnings-as-errors] FILE [FILE...]

输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无命中；1 有命中；2 用法 / IO 错误。

纯标准库实现。
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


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
    "secret-assignment": "立即删除该密钥的本地副本、确认未写入记忆/日志/代码、提醒用户轮换；密钥只许进凭据平台或 PC 密钥文件，禁止出现在文本交付物",
    "secret-aws-key": "立即删除该密钥的本地副本、确认未写入记忆/日志/代码、提醒用户轮换；密钥只许进凭据平台或 PC 密钥文件，禁止出现在文本交付物",
    "secret-github-token": "立即删除该密钥的本地副本、确认未写入记忆/日志/代码、提醒用户轮换；密钥只许进凭据平台或 PC 密钥文件，禁止出现在文本交付物",
    "secret-long-random": "立即删除该密钥的本地副本、确认未写入记忆/日志/代码、提醒用户轮换；密钥只许进凭据平台或 PC 密钥文件，禁止出现在文本交付物",
    "secret-openai-key": "立即删除该密钥的本地副本、确认未写入记忆/日志/代码、提醒用户轮换；密钥只许进凭据平台或 PC 密钥文件，禁止出现在文本交付物",
    "secret-private-key": "立即删除该密钥的本地副本、确认未写入记忆/日志/代码、提醒用户轮换；密钥只许进凭据平台或 PC 密钥文件，禁止出现在文本交付物",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



# ---------------------------------------------------------------------------
# 密钥形态
# ---------------------------------------------------------------------------

ASSIGN_QUOTED_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd)\b\s*[:=]\s*(['\"])((?:(?!\2).){8,}?)\2"
)
ASSIGN_BARE_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd)\b\s*[:=]\s*([A-Za-z0-9_\-./+]{12,})"
)

SPECIFIC_PATTERNS = [
    (
        re.compile(r"-----BEGIN ([A-Z0-9 ]*?)PRIVATE KEY-----"),
        "secret-private-key",
        "私钥",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}"),
        "secret-openai-key",
        "OpenAI 式密钥（sk-）",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])ghp_[A-Za-z0-9]{20,}"),
        "secret-github-token",
        "GitHub 令牌（ghp_）",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"),
        "secret-github-token",
        "GitHub 令牌（github_pat_）",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])"),
        "secret-aws-key",
        "AWS 访问键（AKIA）",
    ),
]

LONG_RANDOM_RE = re.compile(r"[A-Za-z0-9+/]{40,}")

_PLACEHOLDER_EXACT = {
    "null", "none", "true", "false", "required", "optional", "missing", "n/a",
}
_PLACEHOLDER_MARKERS = (
    "your", "example", "placeholder", "xxxx", "<", "${", "{{",
    "redacted", "dummy", "sample",
)


def mask(value: str) -> str:
    """脱敏：只显示前 4 字符 + ***。"""
    return value[:4] + "***" if len(value) > 4 else "***"


def is_placeholder(value: str) -> bool:
    v = value.strip().lower()
    if not v or v in _PLACEHOLDER_EXACT:
        return True
    if len(set(v)) == 1:  # aaaaaaaa / ********
        return True
    return any(m in v for m in _PLACEHOLDER_MARKERS)


def looks_like_bare_secret(value: str) -> bool:
    if is_placeholder(value):
        return False
    has_digit = any(c.isdigit() for c in value)
    has_alpha = any(c.isalpha() for c in value)
    return has_digit and has_alpha


def is_long_random(candidate: str) -> bool:
    return (
        any(c.isupper() for c in candidate)
        and any(c.islower() for c in candidate)
        and any(c.isdigit() for c in candidate)
    )


def _overlaps(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    return any(start < e and s < end for s, e in spans)


def check_line(line: str) -> list[tuple[str, str]]:
    """返回 [(rule, message), ...]。同一处多形态命中只报一条，具体形态优先。"""
    hits: list[tuple[str, str]] = []
    taken: list[tuple[int, int]] = []

    for pattern, rule, label in SPECIFIC_PATTERNS:
        for m in pattern.finditer(line):
            if _overlaps(m.start(), m.end(), taken):
                continue
            if rule == "secret-private-key":
                key_type = (m.group(1) or "").strip() or "GENERIC"
                message = f"疑似{label}（{key_type} PRIVATE KEY）：{mask(m.group(0))}"
            else:
                message = f"疑似{label}：{mask(m.group(0))}"
            hits.append((rule, message))
            taken.append((m.start(), m.end()))

    for m in ASSIGN_QUOTED_RE.finditer(line):
        value = m.group(3)
        if is_placeholder(value):
            continue
        if _overlaps(m.start(3), m.end(3), taken):
            continue
        hits.append(
            (
                "secret-assignment",
                f"疑似硬编码凭据（{m.group(1)}）：{mask(value)}",
            )
        )
        taken.append((m.start(3), m.end(3)))

    for m in ASSIGN_BARE_RE.finditer(line):
        value = m.group(2)
        if not looks_like_bare_secret(value):
            continue
        if _overlaps(m.start(2), m.end(2), taken):
            continue
        hits.append(
            (
                "secret-assignment",
                f"疑似硬编码凭据（{m.group(1)}）：{mask(value)}",
            )
        )
        taken.append((m.start(2), m.end(2)))

    for m in LONG_RANDOM_RE.finditer(line):
        candidate = m.group(0)
        if not is_long_random(candidate):
            continue
        if _overlaps(m.start(), m.end(), taken):
            continue
        hits.append(
            (
                "secret-long-random",
                f"疑似长随机串（{len(candidate)} 字符，大小写数字混合）：{mask(candidate)}",
            )
        )
        taken.append((m.start(), m.end()))

    return hits


def check_file(path: Path) -> list[Finding]:
    text = path.read_text(encoding="utf-8", errors="replace")
    findings: list[Finding] = []
    for idx, line in enumerate(text.splitlines(), 1):
        for rule, message in check_line(line):
            findings.append(Finding(str(path), idx, rule, "error", message))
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
    parser = argparse.ArgumentParser(description="文本密钥形态扫描（命中脱敏输出）。")
    parser.add_argument("files", nargs="+", help="待扫描文件（可多个）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1（本工具当前无 warning 规则，保留统一 CLI）",
    )
    args = parser.parse_args(argv)

    findings: list[Finding] = []
    io_error = False
    for name in args.files:
        path = Path(name)
        if not path.is_file():
            print(f"error: file not found: {name}", file=sys.stderr)
            io_error = True
            continue
        findings.extend(check_file(path))

    errors, warnings = emit(findings, args.json)
    if io_error:
        return 2
    if errors or (args.warnings_as_errors and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
