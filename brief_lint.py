#!/usr/bin/env python3
"""brief_lint.py — 派活简报检查（派活前自检，Anthropic 提炼 K2 机检侧）。

把 deliverable_lint 中可前移的检查前移到派活时刻：简报落盘后、派出前跑，
缺项不派。查四类问题（全部 error 级）：

  (a) 简报四要素：目标 / 边界 / 完成标准 / 停止条件，缺一报错；
  (b) 上下文包段：段须存在，段内文件指针须真实存在（逐个验存在性），
      段内无任何文件指针且未显式声明「无文件指针」报错；
  (c) 工具策略行：须明示选档（自选 / 必须取证 / 指定通道三档选一），
      只罗列三档菜单而未选档报错；
  (d) 回传预算声明：须含回传预算声明；
  (e) 阅读覆盖门：简报出现通读类声称（通读/精读/全文/整本，非否定、非引号内
      提及）时，须含长文阅读条件字段八项（阅读模式/源指纹/覆盖清单/滚动状态/
      证据锚/复述探针/未读声明/成本预算），缺项报错。字段是任务变量，
      不可由角色卡委托代填；
  (f) 步骤→验证（2026-12-14 R78 试用，警告级）：多步简报（明示多步、
      编号步骤 ≥3 或第一步/第二步… ≥3）须含验证行（步骤→验证 / →验证 /
      verify / 验证：），缺失警告。

角色卡委托：简报引用角色卡文件（路径含「角色卡」的 .md）时，
边界 / 停止条件 / 工具策略 / 回传预算可由角色卡承载（派活协议
「引用角色卡即视为边界与停止条件已由卡内模板给出」），机检改为核
角色卡文件真实存在且卡内含对应固定项；目标 / 完成标准 / 上下文包
是任务变量，不可委托，仍须简报自填。引用的角色卡不存在报错。

用法：
  python3 brief_lint.py [--json] [--warnings-as-errors] FILE [FILE...]

输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无 error；1 有 error；2 用法 / IO 错误。

纯标准库实现。路径解析基准：简报所在目录及其上级目录（至家目录）、
workspace、~、当前目录；~/ 与绝对路径
按原样，workspace/ 映射到 。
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
    "brief-missing-element": "按派活协议简报模板补齐缺失要素节（目标/边界/完成标准/停止条件）；根因多为只写目标，缺项不派",
    "brief-context-missing": "补「上下文」节：任务背景、已有结论、相关文件指针；子代理不继承主会话上下文，缺上下文必然返工",
    "brief-context-no-pointer": "上下文节须含可达文件指针（... 路径）；只写背景叙述子代理无从查证",
    "brief-context-pointer-missing": "指针文件不存在：核对路径拼写与落盘状态，先落盘再派活；文件已移动则更新指针",
    "brief-reading-coverage-missing": "补阅读覆盖声明：读了哪些文件、没读哪些、为何够用；防子代理在未读材料上臆测",
    "brief-return-budget-missing": "补回传预算：回传四段（结论/证据指针/未完成项/失败信息）加字数上限；无预算回传必然膨胀",
    "brief-role-card-missing": "引用的角色卡文件不存在：核对角色卡路径或改内联固定项；角色卡须在派活前落盘",
    "brief-tool-policy-missing": "补工具政策声明（可用工具/通道/禁止项）；交互任务须声明 -WindowStyle Hidden",
    "brief-step-verify-missing": "完成标准补「步骤→验证」逐行：每步写明怎么验（测试/回读/探针）；多步活无验证行等于做完无法判定",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



# ---------------------------------------------------------------------------
# 标签识别：要素须以标题 / 加粗标签 / 行首标签形式出现，行文顺带提及不算
# ---------------------------------------------------------------------------


def _label_re(term: str) -> re.Pattern:
    """要素标签：标题含词、**词**、`词`、词：、词是/词为、行首词。"""
    t = re.escape(term)
    suffix = r"(?:行|段|声明|指针)?(?:[（(][^）)]*[）)])?"
    return re.compile(
        r"^#{1,6}\s+.*" + t  # Markdown 标题含词
        + r"|\*\*" + t + suffix + r"\*\*"  # **词** / **词行** / **词（注）**
        + r"|`" + t + r"`"  # `词`
        + r"|" + t + suffix + r"\s*[：:]"  # 词： / 词行： / 词（注）：
        + r"|" + t + r"[是为]"  # 词是… / 词为…
        + r"|^\s*(?:[-*+]\s+|\d+[.、]\s*)?" + t + r"(?:\s|$)"  # 行首标签
    )


def find_label_line(lines: list[str], term: str) -> int | None:
    """返回首个标签行下标（0 基），无则 None。"""
    pattern = _label_re(term)
    for i, line in enumerate(lines):
        if pattern.search(line):
            return i
    return None


# ---------------------------------------------------------------------------
# 规则 (a)：简报四要素
# ---------------------------------------------------------------------------

BRIEF_ELEMENTS = ["目标", "边界", "完成标准", "停止条件"]
# 可由角色卡承载的要素（任务变量 目标 / 完成标准 不可委托）
ROLE_CARD_DELEGATED_ELEMENTS = {"边界", "停止条件"}


def check_elements(
    path: Path, lines: list[str], card_text: str | None
) -> list[Finding]:
    findings: list[Finding] = []
    for term in BRIEF_ELEMENTS:
        if find_label_line(lines, term) is not None:
            continue
        if term in ROLE_CARD_DELEGATED_ELEMENTS and card_text is not None:
            if _card_covers_element(card_text, term):
                continue
            findings.append(
                Finding(
                    str(path),
                    1,
                    "brief-missing-element",
                    "error",
                    f"简报缺「{term}」要素，引用的角色卡内亦未见对应固定项："
                    "四要素（目标/边界/完成标准/停止条件）缺一不派",
                )
            )
            continue
        findings.append(
            Finding(
                str(path),
                1,
                "brief-missing-element",
                "error",
                f"简报缺「{term}」要素：四要素（目标/边界/完成标准/停止条件）缺一不派",
            )
        )
    return findings


def _card_covers_element(card_text: str, term: str) -> bool:
    if term == "边界":
        # 角色卡的边界由工具白名单 / 禁止项 / 指令加载集承载
        return any(k in card_text for k in ("边界", "工具白名单", "禁止"))
    return term in card_text


# ---------------------------------------------------------------------------
# 路径指针提取与存在性核验（提取口径同 ledger_check）
# ---------------------------------------------------------------------------

_FILE_EXTS = (
    r"(?:md|markdown|py|js|ts|tsx|jsx|json|zip|txt|pdf|docx|xlsx|pptx"
    r"|sh|ps1|ya?ml|toml|csv|png|jpe?g|html?|log)"
)
_PATH_PATTERNS = [
    re.compile(r"sandbox://[^\s，。；;、：:）)】\"'`<>|]+"),  # sandbox:// 链接
    re.compile(r"~[^\s，。；;、：:）)】\"'`<>|]+"),  # ~/... 家目录路径
    re.compile(r"/[\w\-./\u4e00-\u9fff]+"),  # /绝对/路径
    re.compile(r"[\w\-.\u4e00-\u9fff]+(?:/[\w\-.\u4e00-\u9fff]+)+"),  # 相对/路径
    re.compile(r"[\w\-.\u4e00-\u9fff]+\." + _FILE_EXTS + r"\b"),  # 裸文件名
]
_BACKTICK_RE = re.compile(r"`([^`]+)`")
_TRAILING_JUNK = "。；;，,、：:）)】》\"'`."
_PLACEHOLDER_CHARS = set("<>{}$")


def _looks_like_path(text: str) -> bool:
    return "/" in text or bool(re.search(r"\." + _FILE_EXTS + r"\b", text))


def _is_placeholder(cand: str) -> bool:
    """模板占位路径（如 tasks/inbox/<日期>-<序号>.md）无法验存在性，跳过。"""
    return any(c in _PLACEHOLDER_CHARS for c in cand) or "…" in cand


def extract_path_candidates(text: str) -> list[str]:
    found: list[str] = []
    for m in _BACKTICK_RE.finditer(text):
        inner = m.group(1).strip().rstrip(_TRAILING_JUNK)
        if inner and _looks_like_path(inner):
            found.append(inner)
    for pattern in _PATH_PATTERNS:
        for m in pattern.finditer(text):
            cand = m.group(0).strip().rstrip(_TRAILING_JUNK)
            if cand and cand not in ("/", "~"):
                found.append(cand)
    # 去重并去掉被更长候选包含的短候选（如 ~/a/b.md 包含 /a/b.md 与 b.md）
    unique = sorted(set(found), key=len, reverse=True)
    kept: list[str] = []
    for cand in unique:
        if _is_placeholder(cand):
            continue
        if not any(cand in longer for longer in kept):
            kept.append(cand)
    return kept


def _resolution_bases(brief_path: Path) -> list[Path]:
    home = Path.home()
    bases: list[Path] = []
    parent = brief_path.resolve().parent
    # 简报所在目录及其上级（至家目录为止），相对指针按近到远解析
    for base in [parent, *parent.parents]:
        bases.append(base)
        if base == home:
            break
    bases.extend(
        [
            home / "workspace",
            home / "workspace",
            home,
            Path.cwd(),
        ]
    )
    seen: set[Path] = set()
    unique: list[Path] = []
    for base in bases:
        if base not in seen:
            seen.add(base)
            unique.append(base)
    return unique


def resolve_pointer(cand: str, brief_path: Path) -> bool:
    """指针是否解析到现有文件/目录。glob 指针须至少命中一个。"""
    cand = cand.strip()
    if cand.startswith("workspace/"):
        p = Path.home() / "workspace" / cand[len("workspace/") :]
        return _exists_or_glob(p)
    if cand.startswith("sandbox://"):
        return False
    p = Path(cand).expanduser()
    if p.is_absolute():
        return _exists_or_glob(p)
    return any(_exists_or_glob(base / p) for base in _resolution_bases(brief_path))


def _exists_or_glob(p: Path) -> bool:
    if any(c in p.name for c in "*?["):
        try:
            return any(p.parent.glob(p.name))
        except OSError:
            return False
    return p.exists()


# ---------------------------------------------------------------------------
# 角色卡引用
# ---------------------------------------------------------------------------

_ROLE_CARD_NAME_RE = re.compile(r"角色卡\s*[:：]\s*`?([^\s`，。；、）)]+)")


def find_role_cards(path: Path, lines: list[str]) -> tuple[list[Finding], str | None]:
    """定位简报引用的角色卡。返回 (发现, 角色卡全文或 None)。

    引用形式：路径含「角色卡」的 .md 指针（全文任意处），或「角色卡：<名>」
    （按 角色卡/<名>.md 解析）。
    """
    findings: list[Finding] = []
    card_texts: list[str] = []
    seen: set[str] = set()

    def consider(cand: str, line_no: int) -> None:
        if cand in seen:
            return
        seen.add(cand)
        if resolve_pointer(cand, path):
            resolved = _resolve_to_path(cand, path)
            if resolved is not None:
                try:
                    card_texts.append(
                        resolved.read_text(encoding="utf-8", errors="replace")
                    )
                except OSError:
                    pass
        else:
            findings.append(
                Finding(
                    str(path),
                    line_no,
                    "brief-role-card-missing",
                    "error",
                    f"简报引用的角色卡「{cand}」不存在：角色卡指针失效，"
                    "边界/停止条件/工具策略/回传预算无从由卡承载",
                )
            )

    for i, line in enumerate(lines, 1):
        for cand in extract_path_candidates(line):
            if "角色卡" in cand and cand.lower().endswith(".md"):
                consider(cand, i)
        for m in _ROLE_CARD_NAME_RE.finditer(line):
            name = m.group(1).rstrip(_TRAILING_JUNK)
            if name.endswith(".md"):
                consider(name, i)
            else:
                consider(f"角色卡/{name}.md", i)

    return findings, ("\n".join(card_texts) if card_texts else None)


def _resolve_to_path(cand: str, brief_path: Path) -> Path | None:
    if cand.startswith("workspace/"):
        p = Path.home() / "workspace" / cand[len("workspace/") :]
        return p if p.is_file() else None
    p = Path(cand).expanduser()
    if p.is_absolute():
        return p if p.is_file() else None
    for base in _resolution_bases(brief_path):
        full = base / p
        if full.is_file():
            return full
    return None


# ---------------------------------------------------------------------------
# 规则 (b)：上下文包段与文件指针
# ---------------------------------------------------------------------------

# 上下文包段的结束标记：下一个标题，或下一个已知固定项标签行
_SECTION_END_LABELS = [
    "目标",
    "边界",
    "完成标准",
    "停止条件",
    "工具策略",
    "回传预算",
    "回传固定字段",
    "失败回传",
    "可达域",
]
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_NO_POINTER_DECL_RE = re.compile(
    r"无(?:文件)?指针|无外部文件|材料全在简报|上下文全在简报"
)


def _is_section_end(line: str, start_level: int) -> bool:
    m = _HEADING_RE.match(line)
    if m:
        return start_level == 0 or len(m.group(1)) <= start_level
    return any(_label_re(term).search(line) for term in _SECTION_END_LABELS)


def find_context_section(lines: list[str]) -> tuple[int, int] | None:
    """返回上下文包段的 (起始行下标, 结束行下标)，无则 None。"""
    start = find_label_line(lines, "上下文包")
    if start is None:
        return None
    m = _HEADING_RE.match(lines[start])
    level = len(m.group(1)) if m else 0
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if _is_section_end(lines[i], level):
            end = i
            break
    return start, end


def check_context_pack(path: Path, lines: list[str]) -> list[Finding]:
    section = find_context_section(lines)
    if section is None:
        return [
            Finding(
                str(path),
                1,
                "brief-context-missing",
                "error",
                "简报缺「上下文包」段：须给相关记忆文件 + 章节指针与产物/证据指针"
                "（只给指针不贴全文），缺指针即缺上下文",
            )
        ]
    start, end = section
    findings: list[Finding] = []
    pointer_count = 0
    for i in range(start, end):
        for cand in extract_path_candidates(lines[i]):
            pointer_count += 1
            if not resolve_pointer(cand, path):
                findings.append(
                    Finding(
                        str(path),
                        i + 1,
                        "brief-context-pointer-missing",
                        "error",
                        f"上下文包指针「{cand}」指向的文件不存在："
                        "指针失效的子代理只能靠猜补上下文，派活前须修正指针",
                    )
                )
    if pointer_count == 0:
        section_text = "\n".join(lines[start:end])
        if not _NO_POINTER_DECL_RE.search(section_text):
            findings.append(
                Finding(
                    str(path),
                    start + 1,
                    "brief-context-no-pointer",
                    "error",
                    "上下文包段内无任何文件指针：须列记忆文件/产物/证据的路径指针，"
                    "确无外部文件时显式声明「无文件指针：<理由>」",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# 规则 (c)：工具策略行（三档选一）
# ---------------------------------------------------------------------------

TOOL_POLICY_TIERS = ["自选", "必须取证", "指定通道"]
_TIER_SELECTION_RE = re.compile(
    r"(?:选档|档位|策略档|本次|默认档)\s*[：:]?\s*\**("
    + "|".join(TOOL_POLICY_TIERS)
    + r")"
    r"|工具策略\s*(?:行)?\s*[（(][^）)]*[）)]?\s*[：:]\s*\**("
    + "|".join(TOOL_POLICY_TIERS)
    + r")"
)


def check_tool_policy(
    path: Path, lines: list[str], card_text: str | None
) -> list[Finding]:
    label_line = find_label_line(lines, "工具策略")
    if label_line is not None:
        window_lines = [lines[label_line]]
        for nxt in lines[label_line + 1 : label_line + 5]:
            if any(
                _label_re(term).search(nxt)
                for term in _SECTION_END_LABELS
                if term != "工具策略"
            ):
                break
            window_lines.append(nxt)
        window = "\n".join(window_lines)
        tiers_present = [t for t in TOOL_POLICY_TIERS if t in window]
        if len(tiers_present) == 1:
            return []
        if len(tiers_present) > 1 and _TIER_SELECTION_RE.search(window):
            return []
        if tiers_present:
            return [
                Finding(
                    str(path),
                    label_line + 1,
                    "brief-tool-policy-missing",
                    "error",
                    "工具策略行只罗列三档（自选/必须取证/指定通道）未选档："
                    "须明示本次选哪一档（如「工具策略：必须取证」）",
                )
            ]
        return [
            Finding(
                str(path),
                label_line + 1,
                "brief-tool-policy-missing",
                "error",
                "工具策略行未选档：须三档选一明示"
                "（自选/必须取证/指定通道），数字结论类默认「必须取证」",
            )
        ]
    if card_text is not None and "工具策略" in card_text:
        if any(t in card_text for t in TOOL_POLICY_TIERS):
            return []
    return [
        Finding(
            str(path),
            1,
            "brief-tool-policy-missing",
            "error",
            "简报缺工具策略行：须三档选一明示（自选/必须取证/指定通道），"
            "或引用含工具策略默认档的角色卡",
        )
    ]


# ---------------------------------------------------------------------------
# 规则 (d)：回传预算声明
# ---------------------------------------------------------------------------


def check_return_budget(
    path: Path, lines: list[str], card_text: str | None
) -> list[Finding]:
    if find_label_line(lines, "回传预算") is not None:
        return []
    if any("回传预算" in line for line in lines):
        return []
    if card_text is not None and "回传预算" in card_text:
        return []
    return [
        Finding(
            str(path),
            1,
            "brief-return-budget-missing",
            "error",
            "简报缺回传预算声明：须声明回传以「结论 + 证据指针」为主体并控制量级"
            "（如 1–2K），或引用含回传预算的角色卡",
        )
    ]


# ---------------------------------------------------------------------------
# 规则 (e)：阅读覆盖门（通读类声称须带长文阅读条件字段）
# ---------------------------------------------------------------------------

READING_CLAIM_WORDS = ["通读", "精读", "全文", "整本"]
READING_COVERAGE_FIELDS = [
    "阅读模式",
    "源指纹",
    "覆盖清单",
    "滚动状态",
    "证据锚",
    "复述探针",
    "未读声明",
    "成本预算",
]
# 否定前缀：不/非/无需/禁止/勿 + 声称词不算声称（如「不通读」「无需精读」）
_CLAIM_NEGATION_RE = re.compile(r"(?:不|非|无需|禁止|勿|未)\s*$")
# 引号内提及（「通读」式元讨论）不算声称，扫描前剔除引号段
_QUOTED_SPAN_RE = re.compile(r"「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"]*\"")


def _find_reading_claim(lines: list[str]) -> tuple[int, str] | None:
    """返回首个通读类声称的 (行下标, 声称词)，无则 None。"""
    for i, line in enumerate(lines):
        scrubbed = _QUOTED_SPAN_RE.sub("", line)
        for word in READING_CLAIM_WORDS:
            start = 0
            while True:
                idx = scrubbed.find(word, start)
                if idx < 0:
                    break
                before = scrubbed[max(0, idx - 4) : idx]
                if not _CLAIM_NEGATION_RE.search(before):
                    return i, word
                start = idx + len(word)
    return None


def check_reading_coverage(path: Path, lines: list[str]) -> list[Finding]:
    claim = _find_reading_claim(lines)
    if claim is None:
        return []
    line_idx, word = claim
    missing = [
        f for f in READING_COVERAGE_FIELDS if find_label_line(lines, f) is None
    ]
    if not missing:
        return []
    return [
        Finding(
            str(path),
            line_idx + 1,
            "brief-reading-coverage-missing",
            "error",
            f"简报含「{word}」类阅读声称但缺长文阅读条件字段："
            + "、".join(missing)
            + "。声称通读/精读/全文/整本的派活须八字段齐全"
            "（阅读模式/源指纹/覆盖清单/滚动状态/证据锚/复述探针/"
            "未读声明/成本预算），缺项不派；字段是任务变量，"
            "不可由角色卡委托代填",
        )
    ]


# ---------------------------------------------------------------------------
# 规则 (f)：步骤→验证（R78 试用，警告级）
# ---------------------------------------------------------------------------

_NUMBERED_STEP_RE = re.compile(r"^\s*\d+\s*[.、)]\s+\S")
_ORDINAL_STEP_RE = re.compile(r"第[一二三四五六七八九十\d]+步")
_VERIFY_LINE_RE = re.compile(
    r"步骤\s*(?:→|->)\s*验证|(?:→|->)\s*验证|\bverify\b|验证\s*[：:]",
    re.IGNORECASE,
)


def check_step_verify(path: Path, lines: list[str]) -> list[Finding]:
    numbered = sum(1 for l in lines if _NUMBERED_STEP_RE.match(l))
    ordinal = len({m for l in lines for m in _ORDINAL_STEP_RE.findall(l)})
    explicit = any("多步" in l for l in lines)
    if not (explicit or numbered >= 3 or ordinal >= 3):
        return []
    if any(_VERIFY_LINE_RE.search(l) for l in lines):
        return []
    return [
        Finding(
            str(path),
            1,
            "brief-step-verify-missing",
            "warning",
            "多步简报缺「步骤→验证」行：完成标准须逐行写明每步的验证方式"
            "（测试/回读/探针），无验证行的多步活做完无法判定（R78 试用）",
        )
    ]


# ---------------------------------------------------------------------------
# 主检查与 CLI
# ---------------------------------------------------------------------------


def check_file(path: Path) -> list[Finding]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    card_findings, card_text = find_role_cards(path, lines)
    findings: list[Finding] = []
    findings.extend(card_findings)
    findings.extend(check_elements(path, lines, card_text))
    findings.extend(check_context_pack(path, lines))
    findings.extend(check_tool_policy(path, lines, card_text))
    findings.extend(check_return_budget(path, lines, card_text))
    findings.extend(check_reading_coverage(path, lines))
    findings.extend(check_step_verify(path, lines))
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
        description="派活简报检查：四要素 / 上下文包指针 / 工具策略选档 / 回传预算。"
    )
    parser.add_argument("files", nargs="+", help="待检查的简报文件（可多个）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1（本工具当前全部规则为 error 级，保留此开关与同族工具一致）",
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
