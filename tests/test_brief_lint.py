"""brief_lint.py 自测：正例应通过（退出码 0），反例应报错（退出码 1）。

覆盖派活前自检四项：简报四要素、上下文包段与指针存在性、
工具策略三档选一、回传预算声明；另含角色卡委托与 CLI 契约。
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "brief_lint.py"


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


ROLE_CARD = (
    "# 角色卡：编码员\n\n"
    "## 工具白名单\n\n允许：读写工作区文件。禁止：对外发送。\n\n"
    "## 工具策略默认档\n\n默认档：自选。\n\n"
    "## 回传固定字段\n\n回传预算 1–2K，四段固定标题。\n\n"
    "## 停止条件模板\n\n失败两次停报。\n"
)


class BriefLintTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "资料.md").write_text("# 资料\n正文。\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, content: str) -> Path:
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def complete_brief(self, **overrides: str) -> str:
        parts = {
            "目标": "- **目标**：完成示例任务。\n",
            "边界": "- **边界**：只改示例目录。\n",
            "上下文包": "- **上下文包**：\n  - `资料.md`：输入资料。\n",
            "完成标准": "- **完成标准**：产物落盘且测试通过。\n",
            "停止条件": "- **停止条件**：失败两次停报。\n",
            "工具策略": "- **工具策略**：必须取证。\n",
            "回传预算": "- **回传预算**：结论 + 证据指针，1–2K。\n",
        }
        parts.update(overrides)
        return "# 派活简报\n\n" + "".join(parts.values())

    # ---- 正例 ----

    def test_complete_brief_passes(self) -> None:
        p = self.write("简报.md", self.complete_brief())
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    def test_heading_style_brief_passes(self) -> None:
        p = self.write(
            "简报.md",
            "# 派活简报\n\n## 目标\n\n完成示例任务。\n\n## 边界\n\n只改示例目录。\n\n"
            "## 上下文包\n\n- `资料.md`：输入资料。\n\n## 完成标准\n\n产物落盘。\n\n"
            "## 停止条件\n\n失败两次停报。\n\n## 工具策略\n\n指定通道：数字必须脚本复算。\n\n"
            "## 回传预算\n\n结论 + 证据指针，1–2K。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_each_tool_policy_tier_passes(self) -> None:
        for tier in ["自选", "必须取证", "指定通道"]:
            with self.subTest(tier=tier):
                p = self.write(
                    "简报.md",
                    self.complete_brief(工具策略=f"- **工具策略**：{tier}。\n"),
                )
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_tool_policy_tier_on_next_line_passes(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                工具策略="- **工具策略**：\n  选档：指定通道（查文件必须回源头）。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_context_pointer_forms_pass(self) -> None:
        (self.dir / "子目录").mkdir()
        (self.dir / "子目录" / "深层.md").write_text("深层。\n", encoding="utf-8")
        p = self.write(
            "简报.md",
            self.complete_brief(
                上下文包=(
                    "- **上下文包**：\n"
                    "  - `子目录/深层.md`：相对路径指针。\n"
                    f"  - `{self.dir}/资料.md`：绝对路径指针。\n"
                )
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_pointer_declaration_passes(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                上下文包="- **上下文包**：无文件指针：材料全在简报正文内。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_output_path_outside_context_not_checked(self) -> None:
        # 产出路径写在完成标准里（尚不存在属正常），不应被上下文包指针检查误报
        p = self.write(
            "简报.md",
            self.complete_brief(
                完成标准="- **完成标准**：产物写入 `尚未生成的产物.md` 并落盘。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # ---- 反例：四要素 ----

    def test_missing_each_element_fails(self) -> None:
        for term in ["目标", "边界", "完成标准", "停止条件"]:
            with self.subTest(term=term):
                p = self.write("简报.md", self.complete_brief(**{term: ""}))
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 1)
                self.assertIn("brief-missing-element", r.stdout)
                self.assertIn(term, r.stdout)

    def test_element_mentioned_in_prose_only_fails(self) -> None:
        # 行文顺带提到「边界」不算要素标签
        p = self.write(
            "简报.md",
            self.complete_brief(
                边界="本任务不涉及边界问题，随意发挥即可。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-missing-element", r.stdout)

    # ---- 反例：上下文包 ----

    def test_missing_context_section_fails(self) -> None:
        p = self.write("简报.md", self.complete_brief(上下文包=""))
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-context-missing", r.stdout)

    def test_context_pointer_not_found_fails(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                上下文包="- **上下文包**：\n  - `不存在的资料.md`：输入资料。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-context-pointer-missing", r.stdout)
        self.assertIn("不存在的资料.md", r.stdout)

    def test_context_section_without_pointer_fails(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                上下文包="- **上下文包**：相关背景子代理自行理解。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-context-no-pointer", r.stdout)

    # ---- 反例：工具策略 ----

    def test_missing_tool_policy_fails(self) -> None:
        p = self.write("简报.md", self.complete_brief(工具策略=""))
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-tool-policy-missing", r.stdout)

    def test_tool_policy_menu_without_selection_fails(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                工具策略=(
                    "- **工具策略行**：三档选一明示——"
                    "**自选**／**必须取证**／**指定通道**。\n"
                )
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-tool-policy-missing", r.stdout)
        self.assertIn("未选档", r.stdout)

    def test_tool_policy_label_without_tier_fails(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(工具策略="- **工具策略**：子代理看着办。\n"),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-tool-policy-missing", r.stdout)

    # ---- 反例：回传预算 ----

    def test_missing_return_budget_fails(self) -> None:
        p = self.write("简报.md", self.complete_brief(回传预算=""))
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-return-budget-missing", r.stdout)

    # ---- 角色卡委托 ----

    def test_role_card_delegation_passes(self) -> None:
        self.write("角色卡/编码员.md", ROLE_CARD)
        p = self.write(
            "简报.md",
            "# 派活简报\n\n引用角色卡：`角色卡/编码员.md`，先读该卡。\n\n"
            "- **目标**：完成示例任务。\n"
            "- **上下文包**：\n  - `资料.md`：输入资料。\n"
            "- **完成标准**：产物落盘且测试通过。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_role_card_by_name_passes(self) -> None:
        self.write("角色卡/编码员.md", ROLE_CARD)
        p = self.write(
            "简报.md",
            "# 派活简报\n\n角色卡：编码员\n\n"
            "- **目标**：完成示例任务。\n"
            "- **上下文包**：\n  - `资料.md`：输入资料。\n"
            "- **完成标准**：产物落盘且测试通过。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_role_card_fails(self) -> None:
        p = self.write(
            "简报.md",
            "# 派活简报\n\n引用角色卡：`角色卡/不存在的角色.md`。\n\n"
            "- **目标**：完成示例任务。\n"
            "- **上下文包**：\n  - `资料.md`：输入资料。\n"
            "- **完成标准**：产物落盘且测试通过。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-role-card-missing", r.stdout)

    def test_role_card_does_not_delegate_task_variables(self) -> None:
        # 引用角色卡后目标/完成标准仍须简报自填
        self.write("角色卡/编码员.md", ROLE_CARD)
        p = self.write(
            "简报.md",
            "# 派活简报\n\n引用角色卡：`角色卡/编码员.md`。\n\n"
            "- **上下文包**：\n  - `资料.md`：输入资料。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-missing-element", r.stdout)
        self.assertIn("目标", r.stdout)
        self.assertIn("完成标准", r.stdout)

    # ---- 阅读覆盖门（规则 e） ----

    COVERAGE_FIELDS = (
        "- **阅读模式**：全覆盖。\n"
        "- **源指纹**：`资料.md`，哈希 abc123，总 10 单元，文本提取。\n"
        "- **覆盖清单**：已读 U01–U10；跳过无；失败无。\n"
        "- **滚动状态**：理解 v1；未决问题无。\n"
        "- **证据锚**：主张 → 节号。\n"
        "- **复述探针**：预注册 3 题，先凭笔记答再回原文核。\n"
        "- **未读声明**：无未读。\n"
        "- **成本预算**：预估 5 万 token，超预算停报。\n"
    )

    def test_reading_claim_without_coverage_fields_fails(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标="- **目标**：通读示例教材并提炼要点。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-reading-coverage-missing", r.stdout)
        self.assertIn("通读", r.stdout)
        self.assertIn("覆盖清单", r.stdout)

    def test_reading_claim_with_all_coverage_fields_passes(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标="- **目标**：通读示例教材并提炼要点。\n"
                + self.COVERAGE_FIELDS
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_reading_claim_partial_coverage_fields_fails(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标=(
                    "- **目标**：精读示例论文。\n"
                    "- **阅读模式**：全覆盖。\n"
                    "- **覆盖清单**：已读全部。\n"
                )
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-reading-coverage-missing", r.stdout)
        self.assertIn("未读声明", r.stdout)
        self.assertIn("成本预算", r.stdout)

    def test_each_claim_word_triggers_gate(self) -> None:
        for word in ["通读", "精读", "全文", "整本"]:
            with self.subTest(word=word):
                p = self.write(
                    "简报.md",
                    self.complete_brief(
                        目标=f"- **目标**：{word}示例材料并出报告。\n"
                    ),
                )
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 1)
                self.assertIn("brief-reading-coverage-missing", r.stdout)

    def test_negated_claim_does_not_trigger_gate(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标="- **目标**：检索式查示例材料，不通读、不精读。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_quoted_claim_mention_does_not_trigger_gate(self) -> None:
        # 引号内提及（如讨论规则本身）不算阅读声称
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标="- **目标**：审查「通读」声称的门控规则是否合理。\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_claim_no_coverage_fields_passes(self) -> None:
        # 无通读类声称的普通简报不受覆盖门影响（complete_brief 本身即是）
        p = self.write("简报.md", self.complete_brief())
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_coverage_fields_not_delegated_by_role_card(self) -> None:
        # 覆盖字段是任务变量：引用角色卡不能代填
        self.write("角色卡/编码员.md", ROLE_CARD)
        p = self.write(
            "简报.md",
            "# 派活简报\n\n引用角色卡：`角色卡/编码员.md`，先读该卡。\n\n"
            "- **目标**：通读示例教材。\n"
            "- **上下文包**：\n  - `资料.md`：输入资料。\n"
            "- **完成标准**：产物落盘且测试通过。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("brief-reading-coverage-missing", r.stdout)

    # ---- CLI 契约 ----

    def test_json_output(self) -> None:
        p = self.write("简报.md", self.complete_brief(回传预算=""))
        r = run_tool("--json", str(p))
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["errors"], 1)
        self.assertEqual(payload["warnings"], 0)
        self.assertEqual(
            payload["findings"][0]["rule"], "brief-return-budget-missing"
        )
        self.assertEqual(payload["findings"][0]["severity"], "error")

    def test_missing_file_exit_2(self) -> None:
        r = run_tool(str(self.dir / "不存在.md"))
        self.assertEqual(r.returncode, 2)

    def test_multiple_files(self) -> None:
        ok = self.write("ok.md", self.complete_brief())
        bad = self.write("bad.md", self.complete_brief(停止条件=""))
        r = run_tool(str(ok), str(bad))
        self.assertEqual(r.returncode, 1)
        self.assertIn("bad.md", r.stdout)
        self.assertNotIn("ok.md", r.stdout)

    # ---- 规则 (f)：步骤→验证（R78） ----

    def test_multistep_without_verify_warns(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标="- **目标**：\n1. 改配置\n2. 跑脚本\n3. 写报告\n"
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("brief-step-verify-missing", r.stdout)

    def test_multistep_with_verify_passes(self) -> None:
        p = self.write(
            "简报.md",
            self.complete_brief(
                目标="- **目标**：\n1. 改配置\n2. 跑脚本\n3. 写报告\n",
                完成标准="- **完成标准**：步骤→验证：改配置→回读；跑脚本→退出码 0。\n",
            ),
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    def test_single_step_without_verify_passes(self) -> None:
        p = self.write("简报.md", self.complete_brief())
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
