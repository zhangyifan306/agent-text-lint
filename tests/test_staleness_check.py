"""staleness_check.py 自测：四项新鲜度检查 + 同主题取代检查的命中与豁免。

全部 warning 级：命中时退出码仍为 0，--warnings-as-errors 时为 1；
IO 错误（输入缺失）退出码 2。用 --today 固定「今天」保证可复现。
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "staleness_check.py"
TODAY = "2026-12-10"


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


class StalenessCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.scenes = self.dir / "scenes"
        self.scenes.mkdir()
        self.goals = self.dir / "goals"
        self.goals.mkdir()
        self.ledger = self.dir / "台账.md"
        self.memory = self.dir / "MEMORY.md"
        self.status = self.dir / "STATUS.md"
        self.write_clean_fixture()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_clean_fixture(self) -> None:
        """一套全部通过的干净夹具，各测试只改一处。"""
        self.ledger.write_text(
            "# 合入台账\n\n| 日期 | 任务 |\n|---|---|\n"
            "| 2026-12-09 | 任务甲 |\n| 2026-12-10 | 任务乙 |\n",
            encoding="utf-8",
        )
        self.status.write_text(
            "# 状态板\n\n更新：2026-12-10 01:55 CST\n\n现行状态正常。\n",
            encoding="utf-8",
        )
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-09\n\n- 一条正常记忆。\n",
            encoding="utf-8",
        )
        (self.scenes / "方法.md").write_text(
            "# 方法\n\n" + "2026.12.09 【方法】真实条目。\n" * 60,
            encoding="utf-8",
        )

    def run_check(self, *extra: str) -> subprocess.CompletedProcess:
        return run_tool(
            "--today", TODAY,
            "--ledger", str(self.ledger),
            "--memory", str(self.memory),
            "--scenes-dir", str(self.scenes),
            "--goals-dir", str(self.goals),
            *extra,
            str(self.status),
        )

    # ---- 基线 ----

    def test_clean_fixture_passes(self) -> None:
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    def test_missing_input_exit_2(self) -> None:
        r = run_tool(
            "--ledger", str(self.dir / "不存在.md"),
            "--memory", str(self.memory),
            "--scenes-dir", str(self.scenes),
            str(self.status),
        )
        self.assertEqual(r.returncode, 2)

    def test_json_output(self) -> None:
        self.status.write_text("# 状态板\n\n更新：2026-12-01\n", encoding="utf-8")
        r = self.run_check("--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(payload["warnings"], 1)
        self.assertEqual(payload["findings"][0]["rule"], "staleness-status-lag")
        self.assertEqual(payload["findings"][0]["severity"], "warning")

    def test_warnings_as_errors_exit_1(self) -> None:
        self.status.write_text("# 状态板\n\n更新：2026-12-01\n", encoding="utf-8")
        r = self.run_check("--warnings-as-errors")
        self.assertEqual(r.returncode, 1)

    # ---- (1) STATUS 落后于台账 ----

    def test_status_lag_warns(self) -> None:
        self.status.write_text("# 状态板\n\n更新：2026-12-07\n", encoding="utf-8")
        r = self.run_check()
        self.assertEqual(r.returncode, 0)
        self.assertIn("staleness-status-lag", r.stdout)
        self.assertIn("[warning]", r.stdout)

    def test_status_lag_one_day_passes(self) -> None:
        # 落后恰好 1 天不报警（阈值为 >1 天）
        self.status.write_text("# 状态板\n\n更新：2026-12-09\n", encoding="utf-8")
        r = self.run_check()
        self.assertNotIn("staleness-status-lag", r.stdout)

    def test_status_without_date_warns(self) -> None:
        self.status.write_text("# 状态板\n\n没有日期。\n", encoding="utf-8")
        r = self.run_check()
        self.assertIn("staleness-status-nodate", r.stdout)

    def test_ledger_future_date_in_body_ignored(self) -> None:
        # 台账正文里的未来日期（免费期至）不算台账最新日期，只看表格首列
        self.ledger.write_text(
            "# 合入台账\n\n| 日期 | 任务 |\n|---|---|\n"
            "| 2026-12-10 | 任务乙（免费至 2026-12-15） |\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-status-lag", r.stdout)

    # ---- (2) scenes 模板空壳 ----

    def test_scenes_shell_warns(self) -> None:
        (self.scenes / "规矩.md").write_text(
            "# 规矩\n\n格式：`时间戳 【规矩】内容`\n\n例子：\n\n"
            "2026.12.08 【规矩】示例规矩\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-scenes-shell", r.stdout)
        self.assertIn("规矩.md", r.stdout)

    def test_scenes_filled_over_1kb_passes(self) -> None:
        # 超过 1KB 即视为已填充，即使仍含示例字样也不报空壳
        (self.scenes / "规矩.md").write_text(
            "# 规矩\n\n例子：见下。\n" + "真实条目。\n" * 200,
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-scenes-shell", r.stdout)

    def test_scenes_small_without_marker_passes(self) -> None:
        # 小于 1KB 但无模板示例标记（如真实短条目）不报
        (self.scenes / "收藏.md").write_text(
            "# 收藏\n\n2026.12.09 一条真实收藏。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-scenes-shell", r.stdout)

    # ---- (3) MEMORY 体积预算 ----

    def test_memory_over_budget_warns(self) -> None:
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-09\n\n" + "- 条目。\n" * 5000,
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-memory-size", r.stdout)

    def test_memory_under_budget_passes(self) -> None:
        r = self.run_check()
        self.assertNotIn("staleness-memory-size", r.stdout)

    # ---- (4) 上次整理日期 ----

    def test_memory_tidy_stale_warns(self) -> None:
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-01\n\n- 条目。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-memory-tidy-stale", r.stdout)

    def test_memory_tidy_exactly_7_days_passes(self) -> None:
        # 距今恰好 7 天不报警（阈值为 >7 天）
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-03\n\n- 条目。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-memory-tidy-stale", r.stdout)

    def test_memory_tidy_missing_date_warns(self) -> None:
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：——\n\n- 条目。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-memory-tidy-nodate", r.stdout)

    def test_memory_tidy_line_missing_warns(self) -> None:
        self.memory.write_text("# MEMORY.md\n\n- 条目。\n", encoding="utf-8")
        r = self.run_check()
        self.assertIn("staleness-memory-tidy-nodate", r.stdout)

    # ---- (5) 同主题取代：退役口径词 ----

    def test_superseded_term_in_memory_warns(self) -> None:
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-09\n\n"
            "- tile+fallback 为 6.66 dB，第二名。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("6.66", r.stdout)

    def test_superseded_term_in_scenes_warns(self) -> None:
        (self.scenes / "信息.md").write_text(
            "# 信息\n\nCFG-A 结果 7.77 dB。\n" + "填充。\n" * 200,
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)

    def test_superseded_term_with_context_passes(self) -> None:
        cases = [
            "- '#10 CFG-A 7.77 dB' retired as a lucky draw。\n",
            "- 6.66 was the original-geometry mean, corrected 2026-12-10。\n",
            "- 旧口径 7.77 已取代，现行 1.70。\n",
            "- 历史记录：\n  当时记为 6.66。\n",
        ]
        for text in cases:
            with self.subTest(text=text.strip()[:30]):
                self.memory.write_text(
                    "# MEMORY.md\n\n上次整理：2026-12-09\n\n" + text,
                    encoding="utf-8",
                )
                r = self.run_check()
                self.assertNotIn("staleness-superseded-term", r.stdout)

    def test_superseded_similar_numbers_pass(self) -> None:
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-09\n\n"
            "- 数值为 17.77 与 7.775、26.66、7.77GB、6.66MB。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-superseded-term", r.stdout)

    def test_superseded_custom_config(self) -> None:
        config = self.dir / "retired.json"
        config.write_text(
            json.dumps({
                "terms": [{"term": "9.99", "pattern": r"(?<![0-9A-Za-z.])9\.99(?!\d)"}],
                "context_markers": ["已取代"],
                "context_window": 1,
            }),
            encoding="utf-8",
        )
        self.memory.write_text(
            "# MEMORY.md\n\n上次整理：2026-12-09\n\n- 旧值 9.99 仍在用；7.77 不在自定义词表。\n",
            encoding="utf-8",
        )
        r = self.run_check("--retired-config", str(config))
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("9.99", r.stdout)
        self.assertNotIn("「7.77」", r.stdout)

    # ---- (5b) 扫描范围扩展：goals/GOAL.md、STATUS、台账 ----

    def test_superseded_term_in_goal_md_warns(self) -> None:
        goal_dir = self.goals / "path-loss"
        goal_dir.mkdir()
        (goal_dir / "GOAL.md").write_text(
            "# GOAL\n\n现行口径：tile+fallback 6.66 dB。\n", encoding="utf-8"
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("GOAL.md", r.stdout)

    def test_superseded_term_in_goal_md_with_context_passes(self) -> None:
        goal_dir = self.goals / "path-loss"
        goal_dir.mkdir()
        (goal_dir / "GOAL.md").write_text(
            "# GOAL\n\n6.66 为旧几何口径，已取代，现行 3.02–3.27。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-superseded-term", r.stdout)

    def test_superseded_term_in_status_warns(self) -> None:
        self.status.write_text(
            "# 状态板\n\n更新：2026-12-10\n\nCFG-A 7.77 dB 为当前最优。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("STATUS.md", r.stdout)

    def test_superseded_term_in_ledger_warns(self) -> None:
        self.ledger.write_text(
            "# 合入台账\n\n| 日期 | 任务 |\n|---|---|\n"
            "| 2026-12-10 | 免费额度优先派活 |\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("免费额度优先", r.stdout)

    def test_missing_goals_dir_skips(self) -> None:
        r = run_tool(
            "--today", TODAY,
            "--ledger", str(self.ledger),
            "--memory", str(self.memory),
            "--scenes-dir", str(self.scenes),
            "--goals-dir", str(self.dir / "不存在的goals"),
            str(self.status),
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    # ---- (5c) 新增退役词条与专属豁免 ----

    def test_bonus_plus10_warns(self) -> None:
        (self.scenes / "方法.md").write_text(
            "# 方法\n\nbonus-x bonus加成 +10，整局期望最优。\n" + "填充。\n" * 200,
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("+10", r.stdout)

    def test_vendor_registering_warns_without_ticket_context(self) -> None:
        goal_dir = self.goals / "goal-7"
        goal_dir.mkdir()
        (goal_dir / "GOAL.md").write_text(
            "# GOAL\n\nVendor 注册进行中，待激活。\n", encoding="utf-8"
        )
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        self.assertIn("注册进行中", r.stdout)

    def test_vendor_registering_with_ticket_context_passes(self) -> None:
        goal_dir = self.goals / "goal-7"
        goal_dir.mkdir()
        (goal_dir / "GOAL.md").write_text(
            "# GOAL\n\nVendor 注册进行中已转工单 123456-000001，待回复。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-superseded-term", r.stdout)

    def test_domain_registering_warns_and_abandoned_passes(self) -> None:
        goal_dir = self.goals / "northwest"
        goal_dir.mkdir()
        goal = goal_dir / "GOAL.md"
        goal.write_text("# GOAL\n\n域名注册进行中。\n", encoding="utf-8")
        r = self.run_check()
        self.assertIn("staleness-superseded-term", r.stdout)
        goal.write_text(
            "# GOAL\n\n域名注册进行中一条已放弃：注册被风控拒，用户决定不搞了。\n",
            encoding="utf-8",
        )
        r = self.run_check()
        self.assertNotIn("staleness-superseded-term", r.stdout)


if __name__ == "__main__":
    unittest.main()
