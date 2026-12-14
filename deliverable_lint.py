#!/usr/bin/env python3
"""deliverable_lint.py — 交付文件检查。

查六类问题：
  (a) 裸占位符与未高亮加粗的【请填写】标记；
  (b) AI 元说明词表（服务腔 / 元说明 / 敷衍式对冲）；
  (c) 已退休数字（非 pre-fix 语境出现即报错）；
  (d) 报告类交付物缺「异见评审」段或显式「未触发（理由）」声明（警告级）；
  (e) 结果/回传类文件缺回传固定字段段（结论/证据指针/未完成项/失败信息
      四段必含；含失败表述时失败信息段内另须 C6 四项要点）
      （警告级，Anthropic 提炼 C4/C6）；
  (f) 异见评审段缺置信分级表述（警告级，Anthropic 提炼 K4 置信门）。
另含 2026-12-08 消融反复失败模式三项转化检查（见
check_ablation_failure_patterns）。

用法：
  python3 deliverable_lint.py [--json] [--warnings-as-errors] FILE [FILE...]

输出：file:line:rule:message（--json 时输出 JSON）。
退出码：0 无 error；1 有 error；2 用法 / IO 错误。

纯标准库实现。词表与退休数字清单均为本文件顶部常量，可直接扩展。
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
    "deliverable-ai-meta": "删除交付文件内的 AI 元注与对用户解释，移入聊天汇报；交付文件只放成品内容",
    "deliverable-bare-placeholder": "裸占位符改为黄色加粗「」待填标记并写明填什么，或直接补齐真实内容",
    "deliverable-broken-verify-cmd": "验证命令不可达：修正路径与参数并实际跑通一次再交付，未跑通的命令不许写进交付物",
    "deliverable-confidence-missing": "结论补置信标注（实测/推导/假设）；未跑过的标 [未实测] 并附最小验证命令",
    "deliverable-dissent-missing": "补异见评审处置节：复审意见逐条采纳或驳回并写理由；判断类交付缺此节视为复审未完成",
    "deliverable-failure-detail-missing": "补失败细节：原始报错、试过什么、卡在哪、剩余选择；只写「失败」无法接棒",
    "deliverable-fill-marker": "待填标记未清零：逐项填实或明确标注待用户提供；交付前 grep「」清零",
    "deliverable-no-coverage-statement": "补覆盖声明：查了什么、没查什么、为何够用；外文研究须带检索记录",
    "deliverable-retired-number": "引用了已退役数字：换现行口径并核对来源；退役数字只许出现在明确标注的旧口径语境",
    "deliverable-return-field-missing": "回传缺字段：按四段（结论/证据指针/未完成项/失败信息）补齐",
    "deliverable-review-network-missing": "补复审网络声明：复审通道、复审者、原文指针；判断类交付须有异构复审",
    "deliverable-status-no-date": "状态断言补日期出处并核最新条目：状态类结论须按日期取最新记录、交叉决策主表/scenes 现行状态（R76），只命中旧条目时扩大检索确认无更新后再断言",
}

def _fix_of(f: Finding) -> str:
    return f.fix or RULE_FIX.get(f.rule, "")



# ---------------------------------------------------------------------------
# 规则 (a)：占位符
# ---------------------------------------------------------------------------

# 裸占位符：出现即报错。填空处须改用黄底加粗的【请填写】标记（见下方）。
BARE_PLACEHOLDER_PATTERNS = [
    (re.compile(r"[（(]\s*待填[写]?\s*[）)]"), "（待填）"),
    (re.compile(r"[（(]\s*待补充\s*[）)]"), "（待补充）"),
    (re.compile(r"【待填[写]?】"), "【待填】"),
    (re.compile(r"【待补充】"), "【待补充】"),
    (re.compile(r"(?<![A-Za-z])TODO(?![A-Za-z])"), "TODO"),
    (re.compile(r"(?<![A-Za-z])TBD(?![A-Za-z])"), "TBD"),
    (re.compile(r"(?<![A-Za-z])X{3,}(?![A-Za-z])"), "XXX"),
]

# 下划线填空线：4 个以上连续下划线。整行只有下划线时视为 Markdown 分隔线，放行。
UNDERSCORE_RUN_RE = re.compile(r"_{4,}")

# 【请填写】须为黄底加粗标记形式。接受以下写法（__ 与 ** 等价）：
#   **【请填写】**
#   <mark>**【请填写】**</mark>
#   ==**【请填写】**==
# 裸【请填写】（无加粗包裹）报错。标记内允许带后缀，如【请填写姓名】。
FILL_MARKER_RE = re.compile(r"【请填写[^】]*】")
ACCEPTED_FILL_RE = re.compile(
    r"\*\*【请填写[^】]*】\*\*"
    r"|__【请填写[^】]*】__"
    r"|<mark>\*\*【请填写[^】]*】\*\*</mark>"
    r"|<mark>__【请填写[^】]*】__</mark>"
    r"|==\*\*【请填写[^】]*】\*\*=="
    r"|==__【请填写[^】]*】__=="
)

# ---------------------------------------------------------------------------
# 规则 (b)：AI 元说明词表（可扩展：往列表里加词即可）
# ---------------------------------------------------------------------------

AI_META_PHRASES = [
    # 服务腔 / 元说明
    "作为AI",
    "作为一个AI",
    "作为人工智能",
    "我是一个AI",
    "我是AI",
    # AI 自称变体（S21 覆盖复审补缝，2026-12-11）：自称形态才命中，
    # 技术语境的「语言模型」一词本身不查。
    "作为语言模型",
    "作为大语言模型",
    "我是一个语言模型",
    "我是一个大语言模型",
    "希望对你有帮助",
    "希望这对你有帮助",
    "希望对您有帮助",
    "希望这对您有帮助",
    "很高兴为您服务",
    "很高兴为您效劳",
    "为您服务是我的荣幸",
    "随时为您服务",
    "仅供参考",
    "不构成建议",
    "不构成任何建议",
    "请放心",
    "我完全理解",
    "好问题",
    "如有任何问题",
    "由AI生成",
    "AI生成内容",
    "本文由AI",
    "本内容由AI",
    # 敷衍式对冲：交付文件里不许用这类话放行未核实事项
    "差不多",
    "应该没问题",
    "看不出来",
    "问题不大",
    # 英文同类
    "As an AI",
    "As a language model",
    "I hope this helps",
    "Happy to help",
]

# ---------------------------------------------------------------------------
# 规则 (c)：退休数字
# ---------------------------------------------------------------------------

# 已退休的头条口径数字：7.77（dB 头条口径）、8.88、n=4321 / 4321。
# 另含同值异写：9.4 dB、4,321。
RETIRED_NUMBER_PATTERNS = [
    (re.compile(r"(?<![0-9A-Za-z.])7\.77(?!\d)"), "7.77"),
    (re.compile(r"(?<![0-9A-Za-z.])8\.88(?!\d)"), "8.88"),
    (re.compile(r"(?<![0-9A-Za-z.])9\.4\s*dB"), "9.4 dB"),
    (re.compile(r"(?<!\d)4,321(?!\d)"), "4,321"),
    (re.compile(r"(?<!\d)4321(?!\d)"), "4321"),
]

# 行内或邻近 3 行含任一标记 → 视为 pre-fix 语境，放行。
RETIRED_CONTEXT_MARKERS = ["pre-fix", "修复前", "退休", "已退休", "旧口径"]
RETIRED_CONTEXT_WINDOW = 3


# ---------------------------------------------------------------------------
# 检查逻辑
# ---------------------------------------------------------------------------


def check_placeholders(path: Path, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(lines, 1):
        for pattern, label in BARE_PLACEHOLDER_PATTERNS:
            if pattern.search(line):
                findings.append(
                    Finding(
                        str(path),
                        idx,
                        "deliverable-bare-placeholder",
                        "error",
                        f"裸占位符「{label}」：填空处须用黄底加粗的【请填写】标记",
                    )
                )
        stripped = line.strip()
        is_rule_line = bool(stripped) and set(stripped) <= {"_", " "}
        if not is_rule_line and UNDERSCORE_RUN_RE.search(line):
            findings.append(
                Finding(
                    str(path),
                    idx,
                    "deliverable-bare-placeholder",
                    "error",
                    "下划线填空线「________」：填空处须用黄底加粗的【请填写】标记",
                )
            )
        accepted_spans = [m.span() for m in ACCEPTED_FILL_RE.finditer(line)]
        for m in FILL_MARKER_RE.finditer(line):
            inside = any(s <= m.start() and m.end() <= e for s, e in accepted_spans)
            if not inside:
                findings.append(
                    Finding(
                        str(path),
                        idx,
                        "deliverable-fill-marker",
                        "error",
                        f"裸标记「{m.group(0)}」：须写成 **【请填写】**"
                        "（或 <mark>**【请填写】**</mark> / ==**【请填写】**==）",
                    )
                )
    return findings


def check_ai_meta(path: Path, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(lines, 1):
        lower = line.lower()
        for phrase in AI_META_PHRASES:
            hit = phrase.lower() in lower if phrase.isascii() else phrase in line
            if hit:
                findings.append(
                    Finding(
                        str(path),
                        idx,
                        "deliverable-ai-meta",
                        "error",
                        f"AI 元说明用语「{phrase}」：交付文件不得含元说明 / 服务腔 / 敷衍式对冲",
                    )
                )
    return findings


def check_retired_numbers(path: Path, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    markers = [m.lower() for m in RETIRED_CONTEXT_MARKERS]
    for idx, line in enumerate(lines, 1):
        hits = [
            (label, m.group(0))
            for pattern, label in RETIRED_NUMBER_PATTERNS
            for m in pattern.finditer(line)
        ]
        if not hits:
            continue
        lo = max(0, idx - 1 - RETIRED_CONTEXT_WINDOW)
        hi = min(len(lines), idx + RETIRED_CONTEXT_WINDOW)
        window = "\n".join(lines[lo:hi]).lower()
        if any(marker in window for marker in markers):
            continue
        seen: set[str] = set()
        for label, matched in hits:
            if label in seen:
                continue
            seen.add(label)
            findings.append(
                Finding(
                    str(path),
                    idx,
                    "deliverable-retired-number",
                    "error",
                    f"退休数字「{matched}」出现在非 pre-fix 语境"
                    "（行内或邻近 3 行无 pre-fix/修复前/退休/旧口径标记）",
                )
            )
    return findings


def check_ablation_failure_patterns(path: Path, lines: list[str]) -> list[Finding]:
    """2026-12-08 消融反复失败模式转化（≥2 次运行同类错误）。

    1. 核对类产物越界断言：含核对裁定却无未覆盖/未验证声明 → warning。
    2. [未实测] 的最小验证命令残缺：邻近命令含 [PATH] 等占位路径 → error。
    3. 审查结论缺网络面刻画：含裁定却无任何网络面表述 → warning。
    """
    findings: list[Finding] = []
    text = "\n".join(lines)
    if re.search(r"核对点|裁定[:：]", text) and not re.search(r"未覆盖|未验证|未核|未实测", text):
        findings.append(Finding(str(path), 1, "deliverable-no-coverage-statement", "warning",
                                "核对类产物缺少未覆盖/未验证声明：核对范围之外的断言无从区分（消融失败模式 1）"))
    for i, line in enumerate(lines, 1):
        if "[未实测]" in line:
            window = "\n".join(lines[i - 1:i + 6])
            if re.search(r"\[PATH\]|<path>|<路径>", window):
                findings.append(Finding(str(path), i, "deliverable-broken-verify-cmd", "error",
                                        "[未实测] 的最小验证命令含占位路径，不可直接运行（消融失败模式 2）"))
    if re.search(r"裁定[:：].*(不装|可装|改造)", text) and not re.search(
            r"urlopen|example\.invalid|网络调用|请求调用|出站请求|外联请求|网络请求.{0,20}[:：]\d", text):
        findings.append(Finding(str(path), 1, "deliverable-review-network-missing", "warning",
                                "审查结论缺少网络面刻画：网络与凭据面未决时不得省略（消融失败模式 3）"))
    return findings


# ---------------------------------------------------------------------------
# 规则 (d)：异见评审机械触发（警告级）
# ---------------------------------------------------------------------------

# 报告类交付物判定：路径含 报告/方案/审查，或 projects/*/ 下的 .md 交付。
DISSENT_REPORT_MARKERS = ["报告", "方案", "审查"]
# 豁免：纯记录/清单类文件（文件名含 记录/清单/备忘）不查。
DISSENT_EXEMPT_MARKERS = ["记录", "清单", "备忘"]
# 通过条件：含「异见评审」段，或显式「未触发（理由）」/「未触发：理由」声明。
DISSENT_NOT_TRIGGERED_RE = re.compile(r"未触发\s*[（(][^）)]+[）)]|未触发\s*[:：]\s*\S")


def is_report_deliverable(path: Path) -> bool:
    name = path.name
    if any(marker in name for marker in DISSENT_EXEMPT_MARKERS):
        return False
    path_str = str(path)
    if any(marker in path_str for marker in DISSENT_REPORT_MARKERS):
        return True
    return path.suffix.lower() == ".md" and "projects" in path.parts


def check_dissent_review(path: Path, lines: list[str]) -> list[Finding]:
    """报告类交付物应含异见评审段或显式未触发声明，缺失警告（不阻断）。"""
    if not is_report_deliverable(path):
        return []
    text = "\n".join(lines)
    if "异见评审" in text or DISSENT_NOT_TRIGGERED_RE.search(text):
        return []
    return [
        Finding(
            str(path),
            1,
            "deliverable-dissent-missing",
            "warning",
            "报告类交付物缺少「异见评审」段或显式「未触发（理由）」声明："
            "多视角评审未机械触发，交付前应补评审或写明未触发理由",
        )
    ]


# ---------------------------------------------------------------------------
# 规则 (e)：回传固定字段（警告级，C4）
# ---------------------------------------------------------------------------

# 结果/回传类文件判定：.md 且（文件名含 结果/回传，或路径含 outbox）。
RETURN_FILE_MARKERS = ["结果", "回传"]
# 必填段：结论 / 证据指针 / 未完成项 / 失败信息四段必含（无失败时失败信息段写「无」）。
# 2026-12-11 S21 覆盖复审补缝：原实现仅在含失败表述时要求失败信息段，
# 与派活协议 C4「四段固定标题」口径不符，现收紧为四段必含（警告级）。
RETURN_REQUIRED_SECTIONS = ["结论", "证据指针", "未完成项", "失败信息"]
RETURN_FAILURE_SECTION = "失败信息"
# C6 失败回传四项要点（失败信息段内机检，警告级）：每项一组关键词，命中任一即算有。
FAILURE_DETAIL_GROUPS = [
    ("失败步骤", re.compile(r"失败步骤|卡在|卡住")),
    ("原始报错摘录", re.compile(r"报错|错误信息|error|exception|退出码|exit\s*code", re.I)),
    ("已试方法", re.compile(r"已试|试过|尝试|已尝试")),
    ("剩余选项", re.compile(r"剩余|选项|下一步|待定")),
]
# 失败表述：命中则失败信息段必填。否定式（无失败/无报错…）先剔除再判定。
FAILURE_EXPRESSION_RE = re.compile(
    r"失败|出错|报错|异常|未通过|不通过|error|failed|failure|exception", re.I
)
FAILURE_NEGATION_RE = re.compile(
    r"无失败|没有失败|未失败|无报错|无异常|无错误|未出错|没有报错|没有异常"
)


def is_return_file(path: Path) -> bool:
    if path.suffix.lower() != ".md":
        return False
    if any(marker in path.name for marker in RETURN_FILE_MARKERS):
        return True
    return "outbox" in str(path).lower()


def _has_section_title(lines: list[str], term: str) -> bool:
    """段标题判定：Markdown 标题含词，或行首加粗/普通标签（词 / **词** 后接冒号或行尾）。"""
    t = re.escape(term)
    title_re = re.compile(
        r"^#{1,6}\s+.*" + t
        + r"|^\s*(?:[-*+]\s+|\d+[.、]\s*)?\*\*" + t + r"\*\*\s*(?:[：:]|$)"
        + r"|^\s*(?:[-*+]\s+|\d+[.、]\s*)?" + t + r"\s*[：:]"
        + r"|^\s*\*\*" + t + r"\*\*\s*$"
    )
    return any(title_re.search(line) for line in lines)


def _section_text(lines: list[str], term: str) -> str | None:
    """取指定段标题行至下一标题（任意级）之间的文本；无此段返回 None。"""
    t = re.escape(term)
    title_re = re.compile(
        r"^#{1,6}\s+.*" + t
        + r"|^\s*(?:[-*+]\s+|\d+[.、]\s*)?\*\*" + t + r"\*\*\s*(?:[：:]|$)"
        + r"|^\s*(?:[-*+]\s+|\d+[.、]\s*)?" + t + r"\s*[：:]"
        + r"|^\s*\*\*" + t + r"\*\*\s*$"
    )
    start = None
    for i, line in enumerate(lines):
        if title_re.search(line):
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if _DISSENT_HEADING_RE.match(lines[j]):
            end = j
            break
    return "\n".join(lines[start:end])


def check_return_fields(path: Path, lines: list[str]) -> list[Finding]:
    """结果/回传类文件应含回传固定字段四段，缺失警告（不阻断）。

    四段必含（失败信息段无失败时写「无」）；文件含失败表述（否定式剔除后）
    时，失败信息段内另须 C6 四项要点（失败步骤/原始报错摘录/已试方法/
    剩余选项），缺项警告。
    """
    if not is_return_file(path):
        return []
    findings: list[Finding] = []
    for term in RETURN_REQUIRED_SECTIONS:
        if not _has_section_title(lines, term):
            findings.append(
                Finding(
                    str(path),
                    1,
                    "deliverable-return-field-missing",
                    "warning",
                    f"回传类文件缺少固定字段段「{term}」："
                    "回传须含结论/证据指针/未完成项/失败信息四段固定标题"
                    "（无失败时失败信息段写「无」），缺段退回补齐",
                )
            )
    # 失败表述判定剔除失败信息段自身（段标题与段内 C6 词汇含「失败」，
    # 不应自触发）；只看段外正文有无真实失败表述。
    section = _section_text(lines, RETURN_FAILURE_SECTION)
    body = "\n".join(lines)
    if section is not None:
        body = body.replace(section, "", 1)
    text = FAILURE_NEGATION_RE.sub("", body)
    if FAILURE_EXPRESSION_RE.search(text):
        if section is not None:
            missing = [
                name for name, pat in FAILURE_DETAIL_GROUPS if not pat.search(section)
            ]
            if missing:
                findings.append(
                    Finding(
                        str(path),
                        1,
                        "deliverable-failure-detail-missing",
                        "warning",
                        "失败信息段缺少 C6 要点「" + "、".join(missing) + "」："
                        "失败回传须含失败步骤/原始报错摘录/已试方法/剩余选项，"
                        "缺项退回补齐",
                    )
                )
    return findings


# ---------------------------------------------------------------------------
# 规则 (f)：置信门（警告级，K4）
# ---------------------------------------------------------------------------

# 置信分级表述：置信 / 高置信 / 中置信 / 低置信 任一（置信分/置信度亦含「置信」）。
CONFIDENCE_RE = re.compile(r"置信|高置信|中置信|低置信")
_DISSENT_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_DISSENT_LABEL_RE = re.compile(r"^\s*(?:\*\*)?异见评审(?:\*\*)?\s*[：:]?\s*$")


def _dissent_sections(lines: list[str]) -> list[tuple[int, int]]:
    """返回异见评审段的 (起始行下标, 结束行下标) 列表。

    段起始：标题含「异见评审」，或独立成行的「异见评审」标签行。
    段结束：下一个同级或更高级标题（标签式起始则任一标题），或文件尾。
    """
    sections: list[tuple[int, int]] = []
    for i, line in enumerate(lines):
        m = _DISSENT_HEADING_RE.match(line)
        if m and "异见评审" in m.group(2):
            level = len(m.group(1))
        elif _DISSENT_LABEL_RE.match(line):
            level = 0
        else:
            continue
        end = len(lines)
        for j in range(i + 1, len(lines)):
            m2 = _DISSENT_HEADING_RE.match(lines[j])
            if m2 and (level == 0 or len(m2.group(1)) <= level):
                end = j
                break
        sections.append((i, end))
    return sections


def check_confidence_gate(path: Path, lines: list[str]) -> list[Finding]:
    """异见评审段内应有置信分级表述，缺失警告（不阻断）。

    豁免：段内为显式「未触发（理由）」声明时无评审发现，置信门不适用。
    """
    findings: list[Finding] = []
    for start, end in _dissent_sections(lines):
        section_text = "\n".join(lines[start:end])
        if DISSENT_NOT_TRIGGERED_RE.search(section_text):
            continue
        if CONFIDENCE_RE.search(section_text):
            continue
        findings.append(
            Finding(
                str(path),
                start + 1,
                "deliverable-confidence-missing",
                "warning",
                "异见评审段缺少置信分级表述（置信/高置信/中置信/低置信）："
                "评审发现须带置信分，低置信发现不进裁定（置信门）",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# 规则 (g)：状态断言须带日期出处（R76，2026-12-12 Wiro 旧条目误判事故）
# ---------------------------------------------------------------------------

STATUS_ASSERTION_RE = re.compile(
    r"(已|未|没|尚未|还没|当时没|已经)(申请|提交|决定|完成|注册|办理|试过|试|审核|批准|落地|执行)"
    r"|(待|等)(人工)?审核|尚未(确认|决定|申请|提交)"
)
DATE_EVIDENCE_RE = re.compile(
    r"\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{2}-\d{2}\b"
    r"|memory/|决策主表|scenes/|流水账"
)


def check_status_assertion(path: Path, lines: list[str]) -> list[Finding]:
    """状态类断言（已/未申请、已决定、待审核等）同行无日期/出处警告。

    边界：lint 只能查断言带没带日期出处，查不了检索是否取了最新条目；
    最新条目核查靠 R76 流程纪律+周一抽查。警告级不阻断。
    """
    findings: list[Finding] = []
    for i, line in enumerate(lines):
        if STATUS_ASSERTION_RE.search(line) and not DATE_EVIDENCE_RE.search(line):
            findings.append(
                Finding(
                    str(path),
                    i + 1,
                    "deliverable-status-no-date",
                    "warning",
                    "状态断言无日期/出处：须标注记录日期并确认取的是最新条目（R76）",
                )
            )
    return findings


def check_file(path: Path) -> list[Finding]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    findings: list[Finding] = []
    findings.extend(check_placeholders(path, lines))
    findings.extend(check_ai_meta(path, lines))
    findings.extend(check_retired_numbers(path, lines))
    findings.extend(check_ablation_failure_patterns(path, lines))
    findings.extend(check_dissent_review(path, lines))
    findings.extend(check_return_fields(path, lines))
    findings.extend(check_confidence_gate(path, lines))
    findings.extend(check_status_assertion(path, lines))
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
        description="交付文件检查：裸占位符 / AI 元说明词表 / 退休数字 / 异见评审触发 / 回传固定字段 / 置信门。"
    )
    parser.add_argument("files", nargs="+", help="待检查的交付文件（可多个）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    parser.add_argument(
        "--warnings-as-errors",
        action="store_true",
        help="warning 也导致退出码 1（warning 规则：异见评审缺失、回传固定字段缺失、置信分级缺失、消融失败模式两项）",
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
