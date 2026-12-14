"""deliverable_lint.py 自测：正例应通过（退出码 0），反例应报错（退出码 1）。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "deliverable_lint.py"


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


class DeliverableLintTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, content: str) -> Path:
        p = self.dir / name
        p.write_text(content, encoding="utf-8")
        return p

    # ---- 正例 ----

    def test_clean_document_passes(self) -> None:
        p = self.write(
            "ok.md",
            "# 实验报告\n\n"
            "姓名：**【请填写】**\n\n"
            "修正后结果为 1.70 dB，样本量 n=1823。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    def test_fill_marker_accepted_forms_pass(self) -> None:
        forms = [
            "姓名：**【请填写】**",
            "姓名：<mark>**【请填写】**</mark>",
            "姓名：==**【请填写】**==",
            "姓名：**【请填写姓名】**",
        ]
        for form in forms:
            with self.subTest(form=form):
                p = self.write("fill.md", form + "\n")
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_retired_number_in_prefix_context_passes(self) -> None:
        cases = [
            "修复前口径为 7.77 dB（pre-fix）。\n",
            "旧口径 8.88 dB 已退休。\n",
            "以下为修复前数字：\n说明文字。\n结果 7.77 dB。\n",
            "结果 4321 个样本。\n甲。\n乙。\n以上为旧口径。\n",
        ]
        for text in cases:
            with self.subTest(text=text[:20]):
                p = self.write("retired_ok.md", text)
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_horizontal_rule_underscores_pass(self) -> None:
        p = self.write("rule.md", "上文。\n\n____\n\n下文。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_similar_numbers_not_flagged(self) -> None:
        p = self.write("ok2.md", "数值为 17.77 与 7.775，编号 14321。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # ---- 反例 ----

    def test_bare_placeholder_fails(self) -> None:
        p = self.write("bad1.md", "姓名：（待填）\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("deliverable-bare-placeholder", r.stdout)

    def test_underscore_blank_fails(self) -> None:
        p = self.write("bad2.md", "学号：________\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("deliverable-bare-placeholder", r.stdout)

    def test_bare_fill_marker_fails(self) -> None:
        p = self.write("bad3.md", "姓名：【请填写】\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("deliverable-fill-marker", r.stdout)

    def test_ai_meta_phrase_fails(self) -> None:
        for phrase in ["希望对你有帮助", "作为AI", "仅供参考", "差不多", "应该没问题"]:
            with self.subTest(phrase=phrase):
                p = self.write("bad4.md", f"结论如上，{phrase}。\n")
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 1)
                self.assertIn("deliverable-ai-meta", r.stdout)

    def test_ai_self_reference_variants_fail(self) -> None:
        # S21 覆盖复审补缝：语言模型自称变体同属 AI 元说明
        for phrase in [
            "作为语言模型，我无法访问实时数据",
            "作为大语言模型，我的训练数据截止于去年",
            "As a language model, I cannot browse",
        ]:
            with self.subTest(phrase=phrase):
                p = self.write("bad5.md", f"{phrase}。\n")
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 1)
                self.assertIn("deliverable-ai-meta", r.stdout)

    def test_language_model_technical_context_passes(self) -> None:
        # 技术语境的「语言模型」一词本身不是自称，不查
        p = self.write("ok.md", "本文讨论语言模型的推理成本与大语言模型的部署形态。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("deliverable-ai-meta", r.stdout)

    def test_retired_number_without_context_fails(self) -> None:
        for text in [
            "结果为 7.77 dB。\n",
            "结果为 8.88 dB。\n",
            "样本 n=4321。\n",
            "样本 4321 个。\n",
        ]:
            with self.subTest(text=text.strip()):
                p = self.write("bad5.md", text)
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 1)
                self.assertIn("deliverable-retired-number", r.stdout)

    def test_retired_context_too_far_fails(self) -> None:
        p = self.write(
            "bad6.md",
            "以下为修复前数字：\n甲。\n乙。\n丙。\n结果 7.77 dB。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("deliverable-retired-number", r.stdout)

    # ---- CLI 契约 ----

    def test_json_output(self) -> None:
        p = self.write("bad7.md", "姓名：（待填）\n")
        r = run_tool("--json", str(p))
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["errors"], 1)
        self.assertEqual(payload["findings"][0]["rule"], "deliverable-bare-placeholder")
        self.assertEqual(payload["findings"][0]["line"], 1)

    def test_missing_file_exit_2(self) -> None:
        r = run_tool(str(self.dir / "不存在.md"))
        self.assertEqual(r.returncode, 2)

    def test_multiple_files(self) -> None:
        ok = self.write("a.md", "正文。\n")
        bad = self.write("b.md", "TODO 待办。\n")
        r = run_tool(str(ok), str(bad))
        self.assertEqual(r.returncode, 1)
        self.assertIn("b.md", r.stdout)


if __name__ == "__main__":
    unittest.main()


class AblationFailurePatternTests(unittest.TestCase):
    """2026-12-08 消融反复失败模式的回归测试。"""

    def run_lint(self, content):
        import subprocess, tempfile, os
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "doc.md")
            open(p, "w", encoding="utf-8").write(content)
            r = subprocess.run(["python3", "deliverable_lint.py", p],
                               capture_output=True, text=True)
            return r

    def test_no_coverage_statement_warns(self):
        r = self.run_lint("核对点1：一致。裁定：保留。\n")
        self.assertIn("deliverable-no-coverage-statement", r.stdout)

    def test_coverage_statement_ok(self):
        r = self.run_lint("核对点1：一致。未覆盖：节选外数据未核。\n")
        self.assertNotIn("deliverable-no-coverage-statement", r.stdout)

    def test_broken_verify_cmd_errors(self):
        r = self.run_lint("[未实测] 最小验证：\n\n```bash\ncd [PATH] && ls\n```\n")
        self.assertIn("deliverable-broken-verify-cmd", r.stdout)
        self.assertEqual(r.returncode, 1)

    def test_review_without_network_warns(self):
        r = self.run_lint("裁定：不装。许可证为 MIT。\n")
        self.assertIn("deliverable-review-network-missing", r.stdout)

    def test_review_with_network_ok(self):
        r = self.run_lint("裁定：不装。代码含网络请求调用，与文档矛盾。\n")
        self.assertNotIn("deliverable-review-network-missing", r.stdout)


class DissentReviewTests(unittest.TestCase):
    """异见评审机械触发检查（警告级）：报告类交付物须含异见评审段或未触发声明。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, content: str) -> Path:
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_report_without_dissent_warns(self) -> None:
        p = self.write("方案报告.md", "# 方案报告\n\n正文结论。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # 警告级不阻断
        self.assertIn("deliverable-dissent-missing", r.stdout)
        self.assertIn("[warning]", r.stdout)

    def test_report_with_dissent_section_passes(self) -> None:
        p = self.write(
            "审查报告.md",
            "# 审查报告\n\n正文。\n\n## 异见评审\n\n反方观点：成本估算偏乐观。\n",
        )
        r = run_tool(str(p))
        self.assertNotIn("deliverable-dissent-missing", r.stdout)

    def test_report_with_not_triggered_statement_passes(self) -> None:
        for stmt in [
            "异见评审未触发（理由：纯数据汇总，无判断分歧）。",
            "未触发（单人小修，无多视角分歧）。",
            "异见评审未触发：本次仅格式调整。",
        ]:
            with self.subTest(stmt=stmt[:20]):
                p = self.write("方案.md", f"# 方案\n\n正文。\n\n{stmt}\n")
                r = run_tool(str(p))
                self.assertNotIn("deliverable-dissent-missing", r.stdout)

    def test_projects_md_without_dissent_warns(self) -> None:
        p = self.write("projects/demo/交付说明.md", "# 交付说明\n\n正文。\n")
        r = run_tool(str(p))
        self.assertIn("deliverable-dissent-missing", r.stdout)

    def test_record_files_exempt(self) -> None:
        for name in ["会议记录.md", "待办清单.md", "备忘.md", "项目记录报告.md"]:
            with self.subTest(name=name):
                p = self.write(f"projects/demo/{name}", "# 文件\n\n正文。\n")
                r = run_tool(str(p))
                self.assertNotIn("deliverable-dissent-missing", r.stdout)

    def test_non_report_file_not_checked(self) -> None:
        p = self.write("随手记.md", "# 随手记\n\n正文。\n")
        r = run_tool(str(p))
        self.assertNotIn("deliverable-dissent-missing", r.stdout)

    def test_dissent_warning_as_error(self) -> None:
        p = self.write("方案报告.md", "# 方案报告\n\n正文。\n")
        r = run_tool("--warnings-as-errors", str(p))
        self.assertEqual(r.returncode, 1)


class ReturnFieldTests(unittest.TestCase):
    """回传固定字段检查（警告级，C4/C6）：结果/回传类文件须含结论/证据指针/未完成项/失败信息四段。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, content: str) -> Path:
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    COMPLETE = (
        "# 任务结果\n\n## 结论\n\n逐条完成。\n\n## 证据指针\n\n- `a.py:1`\n\n"
        "## 未完成项\n\n无。\n\n## 失败信息\n\n无。\n"
    )

    def test_complete_return_passes(self) -> None:
        p = self.write("任务结果.md", self.COMPLETE)
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("deliverable-return-field-missing", r.stdout)

    def test_bold_label_sections_pass(self) -> None:
        p = self.write(
            "任务回传.md",
            "# 回传\n\n**结论**：逐条完成。\n\n**证据指针**：`a.py:1`\n\n**未完成项**：无。\n\n**失败信息**：无。\n",
        )
        r = run_tool(str(p))
        self.assertNotIn("deliverable-return-field-missing", r.stdout)

    def test_missing_each_section_warns(self) -> None:
        sections = {
            "结论": "## 结论\n\n逐条完成。\n\n",
            "证据指针": "## 证据指针\n\n- `a.py:1`\n\n",
            "未完成项": "## 未完成项\n\n无。\n\n",
            "失败信息": "## 失败信息\n\n无。\n",
        }
        for term in sections:
            with self.subTest(term=term):
                body = "".join(v for k, v in sections.items() if k != term)
                p = self.write("任务结果.md", "# 任务结果\n\n" + body)
                r = run_tool(str(p))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # 警告级不阻断
                self.assertIn("deliverable-return-field-missing", r.stdout)
                self.assertIn(term, r.stdout)
                self.assertIn("[warning]", r.stdout)

    def test_section_word_in_prose_does_not_count(self) -> None:
        # 正文顺带提到「未完成项」不算段标题
        p = self.write(
            "任务结果.md",
            "# 任务结果\n\n## 结论\n\n未完成项见下文说明。\n\n## 证据指针\n\n- `a.py:1`\n",
        )
        r = run_tool(str(p))
        self.assertIn("deliverable-return-field-missing", r.stdout)
        self.assertIn("未完成项", r.stdout)

    def test_failure_expression_requires_failure_section(self) -> None:
        p = self.write(
            "任务结果.md",
            "# 任务结果\n\n## 结论\n\n第二步执行失败。\n\n## 证据指针\n\n- 输出片段\n\n"
            "## 未完成项\n\n第二步待重试。\n",
        )
        r = run_tool(str(p))
        self.assertIn("deliverable-return-field-missing", r.stdout)
        self.assertIn("失败信息", r.stdout)

    def test_failure_with_failure_section_passes(self) -> None:
        p = self.write(
            "任务回传.md",
            "# 回传\n\n## 结论\n\n第二步执行失败。\n\n## 证据指针\n\n- 输出片段\n\n"
            "## 未完成项\n\n第二步待重试。\n\n## 失败信息\n\n"
            "失败步骤：第二步。原始报错摘录：x。已试方法：y。剩余选项：z。\n",
        )
        r = run_tool(str(p))
        self.assertNotIn("deliverable-return-field-missing", r.stdout)
        self.assertNotIn("deliverable-failure-detail-missing", r.stdout)

    def test_failure_detail_missing_warns(self) -> None:
        # 失败信息段存在但缺 C6 四项要点 → 警告并列明缺项（S21 补缝）
        p = self.write(
            "任务回传.md",
            "# 回传\n\n## 结论\n\n第二步执行失败。\n\n## 证据指针\n\n- 输出片段\n\n"
            "## 未完成项\n\n第二步待重试。\n\n## 失败信息\n\n失败了。\n",
        )
        r = run_tool(str(p))
        self.assertNotIn("deliverable-return-field-missing", r.stdout)
        self.assertIn("deliverable-failure-detail-missing", r.stdout)
        self.assertIn("原始报错摘录", r.stdout)

    def test_failure_section_always_required(self) -> None:
        # 四段必含：无失败表述时缺失败信息段仍警告（S21 补缝，收紧旧条件口径）
        p = self.write(
            "任务结果.md",
            "# 任务结果\n\n## 结论\n\n全部完成，测试无失败。\n\n"
            "## 证据指针\n\n- 测试输出\n\n## 未完成项\n\n无。\n",
        )
        r = run_tool(str(p))
        self.assertIn("deliverable-return-field-missing", r.stdout)
        self.assertIn("失败信息", r.stdout)

    def test_negated_failure_with_none_section_passes(self) -> None:
        # 无失败时失败信息段写「无」即合规，且不触发 C6 要点检查
        p = self.write(
            "任务结果.md",
            "# 任务结果\n\n## 结论\n\n全部完成，测试无失败。\n\n"
            "## 证据指针\n\n- 测试输出\n\n## 未完成项\n\n无。\n\n"
            "## 失败信息\n\n无。\n",
        )
        r = run_tool(str(p))
        self.assertNotIn("deliverable-return-field-missing", r.stdout)
        self.assertNotIn("deliverable-failure-detail-missing", r.stdout)

    def test_outbox_path_triggers(self) -> None:
        p = self.write("outbox/交付.md", "# 交付\n\n正文。\n")
        r = run_tool(str(p))
        self.assertIn("deliverable-return-field-missing", r.stdout)

    def test_non_return_file_not_checked(self) -> None:
        p = self.write("随手记.md", "# 随手记\n\n正文。\n")
        r = run_tool(str(p))
        self.assertNotIn("deliverable-return-field-missing", r.stdout)

    def test_non_md_not_checked(self) -> None:
        p = self.write("任务结果.txt", "正文。\n")
        r = run_tool(str(p))
        self.assertNotIn("deliverable-return-field-missing", r.stdout)

    def test_return_warning_as_error(self) -> None:
        p = self.write("任务结果.md", "# 任务结果\n\n正文。\n")
        r = run_tool("--warnings-as-errors", str(p))
        self.assertEqual(r.returncode, 1)


class ConfidenceGateTests(unittest.TestCase):
    """置信门检查（警告级，K4）：异见评审段内须有置信分级表述。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, content: str) -> Path:
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_dissent_with_confidence_passes(self) -> None:
        for expr in ["置信：高", "高置信", "中置信", "低置信", "置信分（高/中/低）"]:
            with self.subTest(expr=expr):
                p = self.write(
                    "审查报告.md",
                    f"# 审查报告\n\n正文。\n\n## 异见评审\n\n发现一（{expr}）：数字对不上。\n",
                )
                r = run_tool(str(p))
                self.assertNotIn("deliverable-confidence-missing", r.stdout)

    def test_dissent_without_confidence_warns(self) -> None:
        p = self.write(
            "审查报告.md",
            "# 审查报告\n\n正文。\n\n## 异见评审\n\n反方观点：成本估算偏乐观。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # 警告级不阻断
        self.assertIn("deliverable-confidence-missing", r.stdout)
        self.assertIn("[warning]", r.stdout)

    def test_confidence_outside_section_does_not_count(self) -> None:
        p = self.write(
            "审查报告.md",
            "# 审查报告\n\n主结论置信很高。\n\n## 异见评审\n\n反方观点：成本估算偏乐观。\n\n"
            "## 附录\n\n置信分级说明。\n",
        )
        r = run_tool(str(p))
        self.assertIn("deliverable-confidence-missing", r.stdout)

    def test_not_triggered_section_exempt(self) -> None:
        p = self.write(
            "调研报告.md",
            "# 调研报告\n\n正文。\n\n## 异见评审\n\n未触发（理由）：只读调研，无判断分歧。\n",
        )
        r = run_tool(str(p))
        self.assertNotIn("deliverable-confidence-missing", r.stdout)

    def test_no_dissent_section_no_confidence_warning(self) -> None:
        p = self.write("随手记.md", "# 随手记\n\n正文。\n")
        r = run_tool(str(p))
        self.assertNotIn("deliverable-confidence-missing", r.stdout)

    def test_second_dissent_section_checked(self) -> None:
        p = self.write(
            "审查报告.md",
            "# 审查报告\n\n正文。\n\n## 异见评审\n\n发现一（置信：高）：数字对不上。\n\n"
            "## 复核\n\n正文。\n\n## 异见评审（第二轮）\n\n反方观点：引用有误。\n",
        )
        r = run_tool(str(p))
        self.assertIn("deliverable-confidence-missing", r.stdout)

    def test_confidence_warning_as_error(self) -> None:
        p = self.write(
            "审查报告.md",
            "# 审查报告\n\n正文。\n\n## 异见评审\n\n反方观点：成本估算偏乐观。\n",
        )
        r = run_tool("--warnings-as-errors", str(p))
        self.assertEqual(r.returncode, 1)


class TestStatusAssertion(unittest.TestCase):
    def write(self, name: str, text: str) -> Path:
        d = tempfile.mkdtemp()
        p = Path(d) / name
        p.write_text(text, encoding="utf-8")
        return p

    def test_status_without_date_warns(self) -> None:
        p = self.write("状态.md", "# 状态\n\nWiro 你当时没试，未申请。\n")
        r = run_tool(str(p))
        self.assertIn("deliverable-status-no-date", r.stdout)

    def test_status_with_date_ok(self) -> None:
        p = self.write("状态.md", "# 状态\n\n某申请 2026-12-10 已提交，等人工审核（memory/2026-12-10.md）。\n")
        r = run_tool(str(p))
        self.assertNotIn("deliverable-status-no-date", r.stdout)
