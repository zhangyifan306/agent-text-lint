"""dispatch_lint.py 自测：通道台账并发 + 交互计划任务隐藏窗口。

全部 warning 级：命中时退出码仍为 0，--warnings-as-errors 时为 1；
IO 错误（输入缺失）退出码 2。
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "dispatch_lint.py"

LEDGER_HEAD = (
    "# 通道使用台账\n\n"
    "| 日期 | 任务 | 类型 | 通道 | 例外原因 |\n"
    "|---|---|---|---|---|\n"
)


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


class DispatchLintTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ledger = self.dir / "通道使用台账.md"
        self.script = self.dir / "probe.ps1"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_ledger(self, rows: str) -> None:
        self.ledger.write_text(LEDGER_HEAD + rows, encoding="utf-8")

    # ---- (a) 通道台账并发 ----

    def test_overlap_ranges_warn(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 22:38–22:50 | 复审乙 | 判断 | Gemini 网页 9222 | —（合规） |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispatch-channel-overlap", r.stdout)
        self.assertIn("复审甲", r.stdout)

    def test_sequential_ranges_pass(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 22:41–22:50 | 复审乙 | 判断 | Gemini 网页 9222 | —（合规） |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel", r.stdout)

    def test_serial_marker_exempts_overlap(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 22:38–22:50 | 复审乙 | 判断 | Gemini 网页 9222 | 排队：9222 释放后执行 |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel-overlap", r.stdout)

    def test_different_channels_no_overlap(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 22:38–22:50 | 复审乙 | 判断 | Claude 网页 9223 | —（合规） |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel", r.stdout)

    def test_mechanical_rows_ignored(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 探针甲 | 机械 | Gemini 网页 9222 | — |\n"
            "| 2026-12-11 22:38–22:50 | 探针乙 | 机械 | Gemini 网页 9222 | — |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel", r.stdout)

    def test_untimed_multi_rows_warn_time_missing(self) -> None:
        self.write_ledger(
            "| 2026-12-11 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 | 复审乙 | 判断 | Gemini 网页 9222 | —（合规） |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispatch-channel-time-missing", r.stdout)
        self.assertNotIn("dispatch-channel-overlap", r.stdout)

    def test_local_channel_parallel_passes(self) -> None:
        self.write_ledger(
            "| 2026-12-11 | 审查甲 | 判断 | 本地子代理 | 通道门设立前补记 |\n"
            "| 2026-12-11 | 审查乙 | 判断 | 本地子代理 | 通道门设立前补记 |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel", r.stdout)

    def test_single_untimed_row_passes(self) -> None:
        self.write_ledger(
            "| 2026-12-11 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel", r.stdout)

    def test_same_start_instant_overlaps_range(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 22:35 | 复审乙 | 判断 | Gemini 网页 9222 | —（合规） |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispatch-channel-overlap", r.stdout)

    def test_weekly_stats_table_not_parsed_as_rows(self) -> None:
        self.write_ledger(
            "| 2026-12-11 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "\n## 周度统计\n\n"
            "| 周 | 判断类总数 | 走网页通道 | 已记录例外 | 使用率（除例外） | 备注 |\n"
            "|---|---|---|---|---|---|\n"
            "| 2026-12-11（单日补记） | 19 | 3 | 16 | — | 门设立前不计 |\n"
        )
        r = run_tool(str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-channel", r.stdout)

    # ---- (b) 交互计划任务隐藏窗口 ----

    def test_interactive_powershell_without_hidden_warns(self) -> None:
        self.script.write_text(
            'schtasks /create /tn OFMProbeOnce2 /tr "powershell -NoProfile -File D:\\scripts\\ofm-probe.ps1" /sc once /st 23:59 /it /f\n',
            encoding="utf-8",
        )
        r = run_tool(str(self.script))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispatch-interactive-task-visible", r.stdout)

    def test_interactive_powershell_with_hidden_passes(self) -> None:
        self.script.write_text(
            'schtasks /create /tn HidePsOnce /tr "powershell -NoProfile -WindowStyle Hidden -File D:\\scripts\\hide.ps1" /sc once /st 23:59 /it /f\n',
            encoding="utf-8",
        )
        r = run_tool(str(self.script))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-interactive", r.stdout)

    def test_noninteractive_task_passes(self) -> None:
        self.script.write_text(
            'schtasks /create /tn NightJob /tr "powershell -NoProfile -File D:\\scripts\\job.ps1" /sc daily /st 03:00 /f\n',
            encoding="utf-8",
        )
        r = run_tool(str(self.script))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-interactive", r.stdout)

    def test_wscript_launcher_passes(self) -> None:
        self.script.write_text(
            'schtasks /create /tn HiddenJob /tr "wscript D:\\scripts\\launch-hidden.vbs" /sc once /st 23:59 /it /f\n',
            encoding="utf-8",
        )
        r = run_tool(str(self.script))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-interactive", r.stdout)

    def test_continuation_line_hidden_passes(self) -> None:
        self.script.write_text(
            'schtasks /create /tn ContJob `\n'
            '  /tr "powershell -NoProfile -WindowStyle Hidden -File D:\\scripts\\job.ps1" `\n'
            '  /sc once /st 23:59 /it /f\n',
            encoding="utf-8",
        )
        r = run_tool(str(self.script))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("dispatch-interactive", r.stdout)

    def test_schtasks_in_python_string_warns(self) -> None:
        py = self.dir / "make_task.py"
        py.write_text(
            'cmd = \'schtasks /create /tn PyJob /tr "powershell -File job.ps1" /sc once /st 23:59 /it /f\'\n',
            encoding="utf-8",
        )
        r = run_tool(str(py))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispatch-interactive-task-visible", r.stdout)

    # ---- CLI 约定 ----

    def test_json_output(self) -> None:
        self.write_ledger(
            "| 2026-12-11 22:33–22:40 | 复审甲 | 判断 | Gemini 网页 9222 | —（合规） |\n"
            "| 2026-12-11 22:38–22:50 | 复审乙 | 判断 | Gemini 网页 9222 | —（合规） |\n"
        )
        r = run_tool("--json", str(self.ledger))
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["errors"], 0)
        self.assertEqual(payload["warnings"], 1)
        self.assertEqual(payload["findings"][0]["rule"], "dispatch-channel-overlap")

    def test_warnings_as_errors_exit_1(self) -> None:
        self.script.write_text(
            'schtasks /create /tn VisJob /tr "powershell -File job.ps1" /sc once /st 23:59 /it /f\n',
            encoding="utf-8",
        )
        r = run_tool("--warnings-as-errors", str(self.script))
        self.assertEqual(r.returncode, 1)

    def test_missing_file_exit_2(self) -> None:
        r = run_tool(str(self.dir / "不存在.md"))
        self.assertEqual(r.returncode, 2)

    def test_clean_file_no_findings(self) -> None:
        plain = self.dir / "普通文档.md"
        plain.write_text("# 普通文档\n\n没有台账表，也没有计划任务。\n", encoding="utf-8")
        r = run_tool(str(plain))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    # ---- (c) diff 规模告警（R77） ----

    def test_oversize_diff_warns(self) -> None:
        diff = self.dir / "big.patch"
        body = "".join(f"+line{i}\n" for i in range(301))
        diff.write_text(
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n" + body,
            encoding="utf-8",
        )
        r = run_tool(str(diff))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dispatch-diff-oversize", r.stdout)

    def test_small_diff_passes(self) -> None:
        diff = self.dir / "small.patch"
        diff.write_text(
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n+one\n-two\n",
            encoding="utf-8",
        )
        r = run_tool(str(diff))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
