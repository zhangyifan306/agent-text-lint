#!/usr/bin/env python3
"""skill_lint.py — SKILL.md 检查。

查三类问题：
  (1) 「Available connectors」节：若只含通用样板两条
      （connector_search/skill_search 句与 Custom Connectors 句）或为空，报错；
  (2) frontmatter 完整性：有 frontmatter 时须有 name 与 description 字段，缺失报错；
      无 frontmatter 的旧格式技能报 warning 不报错；
  (3) 与代码镜像提示：技能目录存在代码文件时，代码中定义的函数名
      出现在 SKILL.md 代码块外 ≥3 次，报 warning（文档不应长段复述代码）；
  (4) 路由碰撞（--collision 时）：对全部目标技能的 frontmatter
      description 两两算词频余弦相似度，≥0.75 报 error、≥0.5 报
      warning（同名技能的镜像副本不算碰撞，跳过）。
      ⚠ 阈值 0.5/0.75 借自上游 run-evals，未经小样本实测校准，
      置信度降级：命中只说明「描述可分性存疑、值得人看一眼」，
      不证明路由必然误触发；基线见 projects/x-review-2131401038741819659/
      碰撞基线-2026-12-12.md，作棘轮对照（新增碰撞对须解释）。

用法：
  python3 skill_lint.py [--json] [--warnings-as-errors] SKILL.md|SKILL_DIR [...]
  python3 skill_lint.py --collision skills/*/SKILL.md ...

参数可为 SKILL.md 文件路径，或技能目录（自动取目录下 SKILL.md）。
输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无 error（warning 不导致失败，除非加 --warnings-as-errors）；
        1 有 error；2 用法 / IO 错误。

纯标准库实现。
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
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
    "skill-code-mirror": "SKILL.md 内镜像了代码正文：改为指针引用源文件，防双份漂移",
    "skill-connectors-boilerplate": "删除连接器样板段：技能文件只写本技能特有流程，通用连接器说明走 connector 文档",
    "skill-frontmatter-description": "补 frontmatter description：写清触发场景与边界，description 是技能被选中的依据",
    "skill-frontmatter-malformed": "修复 frontmatter YAML 格式（键名、缩进、引号）",
    "skill-frontmatter-missing": "文件头补 YAML frontmatter（name 加 description）",
    "skill-frontmatter-name": "frontmatter name 与目录名不一致：统一为目录名",
    "skill-description-collision": "两技能 description 过近、路由可分性存疑：在 description 里写清与近义技能的区别与不用场景（阈值未经小样本实测，置信度降级，先人判是否真碰撞）",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



# ---------------------------------------------------------------------------
# 规则 (2)：frontmatter
# ---------------------------------------------------------------------------


def parse_frontmatter(lines: list[str]) -> tuple[dict[str, str] | None, bool]:
    """返回 (字段字典或 None, 是否畸形)。

    文件不以 --- 开头 → (None, False)，视为旧格式（无 frontmatter）。
    以 --- 开头但 200 行内无闭合 --- → (None, True)。
    """
    if not lines or lines[0].strip() != "---":
        return None, False
    for i in range(1, min(len(lines), 200)):
        if lines[i].strip() in ("---", "..."):
            fields: dict[str, str] = {}
            for bl in lines[1:i]:
                m = re.match(r"^([A-Za-z_][\w\-]*)\s*:\s*(.*)$", bl)
                if m:
                    val = m.group(2).strip().strip("'\"")
                    if val in ("|", ">", "|-", ">-", "|+", ">+"):
                        val = "(block scalar)"
                    fields[m.group(1).lower()] = val
            return fields, False
    return None, True


def check_frontmatter(path: Path, lines: list[str]) -> list[Finding]:
    fields, malformed = parse_frontmatter(lines)
    if malformed:
        return [
            Finding(
                str(path),
                1,
                "skill-frontmatter-malformed",
                "error",
                "frontmatter 以 --- 开头但未闭合（200 行内无结束 ---）",
            )
        ]
    if fields is None:
        return [
            Finding(
                str(path),
                1,
                "skill-frontmatter-missing",
                "warning",
                "无 frontmatter（旧格式技能）：建议补 name 与 description 字段",
            )
        ]
    findings: list[Finding] = []
    if not fields.get("name"):
        findings.append(
            Finding(
                str(path),
                1,
                "skill-frontmatter-name",
                "error",
                "frontmatter 缺 name 字段（或为空）",
            )
        )
    if not fields.get("description"):
        findings.append(
            Finding(
                str(path),
                1,
                "skill-frontmatter-description",
                "error",
                "frontmatter 缺 description 字段（或为空）",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# 规则 (1)：Available connectors 样板节
# ---------------------------------------------------------------------------


def find_section(lines: list[str], title_re: re.Pattern) -> tuple[int | None, int | None]:
    """返回 (标题行下标, 节结束下标)；节结束为下一个同级或更高级标题处。"""
    start: int | None = None
    level = 0
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
        if not m:
            continue
        if start is None and title_re.search(m.group(2)):
            start = i
            level = len(m.group(1))
            continue
        if start is not None and len(m.group(1)) <= level:
            return start, i
    if start is not None:
        return start, len(lines)
    return None, None


def section_items(sec_lines: list[str]) -> list[str]:
    """把节内容切成条目：项目符号为一条，段落为一条，子标题不计条目。"""
    items: list[str] = []
    cur: str | None = None
    for line in sec_lines:
        if re.match(r"^\s*#{1,6}\s", line):
            if cur:
                items.append(cur)
                cur = None
            continue
        m = re.match(r"^\s*[-*+]\s+(.*)$", line)
        if m:
            if cur:
                items.append(cur)
            cur = m.group(1)
            continue
        if line.strip():
            cur = (cur + " " + line.strip()) if cur else line.strip()
        else:
            if cur:
                items.append(cur)
                cur = None
    if cur:
        items.append(cur)
    return items


def is_boilerplate_item(item: str) -> bool:
    low = item.lower()
    # 样板一：connector_search / skill_search 句
    if "connector_search" in low and "skill_search" in low:
        return True
    # 样板二：Custom Connectors 句
    if "custom connectors and mcps" in low or "nothing here fits" in low:
        return True
    return False


def check_connectors_section(path: Path, lines: list[str]) -> list[Finding]:
    start, end = find_section(lines, re.compile(r"available\s+connectors", re.I))
    if start is None or end is None:
        return []
    items = section_items(lines[start + 1 : end])
    substantive = [
        it for it in items if not is_boilerplate_item(it) and len(it.strip()) >= 8
    ]
    if substantive:
        return []
    if not items:
        msg = "「Available connectors」节为空：未列任何真实连接器"
    else:
        msg = (
            "「Available connectors」节只含通用样板"
            "（connector_search/skill_search 句与 Custom Connectors 句），未列真实连接器"
        )
    return [
        Finding(str(path), start + 1, "skill-connectors-boilerplate", "error", msg)
    ]


# ---------------------------------------------------------------------------
# 规则 (3)：与代码镜像提示
# ---------------------------------------------------------------------------

CODE_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs",
    ".sh", ".bash", ".rb", ".go", ".php",
}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

FUNC_PATTERNS = [
    re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(", re.M),  # Python / Ruby
    re.compile(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\("),  # JS function 声明
    re.compile(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?"
        r"(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
    ),  # JS 箭头函数
    re.compile(r"^\s*([A-Za-z_]\w*)\s*\(\)\s*\{", re.M),  # Shell 函数
    re.compile(r"\bfunc\s+(?:\([^)]*\)\s+)?([A-Za-z_]\w*)\s*\("),  # Go
]

# 过于通用的函数名不参与镜像判定，避免噪声。
FUNC_STOPLIST = {"main", "run", "setup", "init", "test", "help"}
MIRROR_MIN_OCCURRENCES = 3


def _is_distinctive_name(name: str) -> bool:
    """函数名须有足够可辨识度才参与镜像判定。

    snake_case / camelCase / PascalCase 形态的命名在正文中不易撞词，长度 ≥3 即可；
    纯小写单词（如 read、name、has）与英文正文常用词高度重叠，须长度 ≥5。
    """
    if len(name) < 3:
        return False
    if "_" in name or any(c.isupper() for c in name[1:]):
        return True
    return len(name) >= 5


def collect_code_files(skill_dir: Path) -> list[Path]:
    files: list[Path] = []
    if not skill_dir.is_dir():
        return files
    for p in sorted(skill_dir.rglob("*")):
        if len(files) >= 300:
            break
        rel_parts = p.relative_to(skill_dir).parts
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        if p.is_file() and p.suffix.lower() in CODE_EXTS:
            try:
                if p.stat().st_size <= 1_000_000:
                    files.append(p)
            except OSError:
                continue
    return files


def extract_functions(code_files: list[Path]) -> dict[str, set[str]]:
    funcs: dict[str, set[str]] = {}
    for p in code_files:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for pattern in FUNC_PATTERNS:
            for m in pattern.finditer(text):
                name = m.group(1)
                if (
                    not _is_distinctive_name(name)
                    or name in FUNC_STOPLIST
                    or name.startswith("__")
                ):
                    continue
                funcs.setdefault(name, set()).add(p.name)
    return funcs


def strip_fenced_blocks(text: str) -> str:
    out: list[str] = []
    in_fence = False
    fence_marker = ""
    for line in text.splitlines():
        m = re.match(r"^\s*(```|~~~)", line)
        if m:
            if not in_fence:
                in_fence = True
                fence_marker = m.group(1)
            elif m.group(1) == fence_marker:
                in_fence = False
            continue
        if not in_fence:
            out.append(line)
    return "\n".join(out)


def first_line_outside_fence(lines: list[str], name: str) -> int:
    pattern = re.compile(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])")
    in_fence = False
    fence_marker = ""
    for idx, line in enumerate(lines, 1):
        m = re.match(r"^\s*(```|~~~)", line)
        if m:
            if not in_fence:
                in_fence = True
                fence_marker = m.group(1)
            elif m.group(1) == fence_marker:
                in_fence = False
            continue
        if not in_fence and pattern.search(line):
            return idx
    return 1


def check_code_mirror(path: Path, lines: list[str]) -> list[Finding]:
    skill_dir = path.parent
    code_files = collect_code_files(skill_dir)
    if not code_files:
        return []
    funcs = extract_functions(code_files)
    if not funcs:
        return []
    body = strip_fenced_blocks("\n".join(lines))
    findings: list[Finding] = []
    for name in sorted(funcs):
        count = len(
            re.findall(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])", body)
        )
        if count >= MIRROR_MIN_OCCURRENCES:
            sources = "、".join(sorted(funcs[name]))
            findings.append(
                Finding(
                    str(path),
                    first_line_outside_fence(lines, name),
                    "skill-code-mirror",
                    "warning",
                    f"函数名「{name}」（定义于 {sources}）在 SKILL.md 代码块外出现 "
                    f"{count} 次：文档疑似长段复述代码，建议改为指向代码文件",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# 规则 (4)：description 路由碰撞（--collision，阈值置信度降级见文件头）
# ---------------------------------------------------------------------------

# ⚠ warn 0.5 / error 0.75 借自 addyosmani/agent-skills run-evals，
# 未经我方小样本实测校准，置信度降级标注（2026-12-12 P0）。
COLLISION_WARN = 0.5
COLLISION_ERROR = 0.75

_TOKEN_STOP = {
    "the", "a", "an", "and", "or", "to", "of", "for", "in", "on", "with",
    "when", "use", "using", "used", "user", "users", "skill", "skills",
    "is", "are", "be", "by", "at", "from", "into", "that", "this", "it",
}


def extract_description(lines: list[str]) -> str:
    """取 frontmatter description 全文（含块标量与缩进续行）。"""
    if not lines or lines[0].strip() != "---":
        return ""
    end = None
    for i in range(1, min(len(lines), 200)):
        if lines[i].strip() in ("---", "..."):
            end = i
            break
    if end is None:
        return ""
    out: list[str] = []
    collecting = False
    for bl in lines[1:end]:
        m = re.match(r"^([A-Za-z_][\w\-]*)\s*:\s*(.*)$", bl)
        if m:
            collecting = m.group(1).lower() == "description"
            if collecting:
                val = m.group(2).strip().strip("'\"")
                if val not in ("|", ">", "|-", ">-", "|+", ">+", ""):
                    out.append(val)
            continue
        if collecting and bl[:1] in (" ", "\t") and bl.strip():
            out.append(bl.strip())
    return " ".join(out)


def tokenize_description(text: str) -> Counter:
    """英文按词、中文按 bigram 切分（description 中英混排，无分词器依赖）。"""
    tokens: Counter = Counter()
    for w in re.findall(r"[a-z][a-z0-9_\-]*", text.lower()):
        if len(w) >= 2 and w not in _TOKEN_STOP:
            tokens[w] += 1
    for run in re.findall(r"[一-鿿]+", text):
        if len(run) == 1:
            tokens[run] += 1
        else:
            for i in range(len(run) - 1):
                tokens[run[i:i + 2]] += 1
    return tokens


def cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(a[t] * b[t] for t in a.keys() & b.keys())
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(
        sum(v * v for v in b.values())
    )
    return dot / norm if norm else 0.0


def check_collisions(
    skills: list[tuple[Path, str, str]],
    warn: float = COLLISION_WARN,
    error: float = COLLISION_ERROR,
) -> list[Finding]:
    """skills: [(path, name, description)]；同名镜像对跳过。"""
    vecs = [(p, n, tokenize_description(d)) for p, n, d in skills if d]
    findings: list[Finding] = []
    for i in range(len(vecs)):
        for j in range(i + 1, len(vecs)):
            (pa, na, va), (pb, nb, vb) = vecs[i], vecs[j]
            if na and na == nb:
                continue  # 同一技能的镜像副本（custom ↔ shared），非碰撞
            sim = cosine(va, vb)
            if sim >= error:
                severity = "error"
            elif sim >= warn:
                severity = "warning"
            else:
                continue
            findings.append(
                Finding(
                    str(pa), 1, "skill-description-collision", severity,
                    f"description 与「{nb or pb.parent.name}」（{pb}）余弦相似度 "
                    f"{sim:.3f}（warn≥{warn}/error≥{error}，阈值未经小样本实测、"
                    f"置信度降级）：路由可分性存疑",
                )
            )
    findings.sort(key=lambda f: f.message, reverse=True)
    return findings


# ---------------------------------------------------------------------------
# 主检查与 CLI
# ---------------------------------------------------------------------------


def check_file(path: Path) -> list[Finding]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    findings: list[Finding] = []
    findings.extend(check_frontmatter(path, lines))
    findings.extend(check_connectors_section(path, lines))
    findings.extend(check_code_mirror(path, lines))
    findings.sort(key=lambda f: (f.line, f.rule))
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
        description="SKILL.md 检查：connectors 样板节 / frontmatter / 代码镜像。"
    )
    parser.add_argument(
        "targets", nargs="+", help="SKILL.md 文件路径，或技能目录（自动取 SKILL.md）"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1",
    )
    parser.add_argument(
        "--collision",
        action="store_true",
        help="对全部目标的 description 两两做余弦碰撞检查"
        "（warn 0.5/error 0.75，阈值未经小样本实测，置信度降级）",
    )
    parser.add_argument("--collision-warn", type=float, default=COLLISION_WARN)
    parser.add_argument("--collision-error", type=float, default=COLLISION_ERROR)
    args = parser.parse_args(argv)

    findings: list[Finding] = []
    io_error = False
    skills: list[tuple[Path, str, str]] = []
    for name in args.targets:
        target = Path(name)
        if target.is_dir():
            target = target / "SKILL.md"
        if not target.is_file():
            print(f"error: SKILL.md not found: {name}", file=sys.stderr)
            io_error = True
            continue
        findings.extend(check_file(target))
        if args.collision:
            lines = target.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
            fields, _ = parse_frontmatter(lines)
            skills.append(
                (
                    target,
                    (fields or {}).get("name", "") or target.parent.name,
                    extract_description(lines),
                )
            )
    if args.collision:
        findings.extend(
            check_collisions(skills, args.collision_warn, args.collision_error)
        )

    errors, warnings = emit(findings, args.json)
    if io_error:
        return 2
    if errors or (args.warnings_as_errors and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
