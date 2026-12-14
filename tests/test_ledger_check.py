"""ledger_check.py 自测：正例应通过（退出码 0），反例应报错（退出码 1）。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "ledger_check.py"

# 归一化后 44 字（>40），用于双写检测
LONG_DECL = "宣言台账轻量版并入记忆规矩每周一例行扫描未闭行并对超期未处置条目当场处置或向用户报告说明"


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


class LedgerCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.target = self.dir / "落点文件.md"
        self.target.write_text("落点内容。\n", encoding="utf-8")
        self.memory = self.dir / "MEMORY.md"
        self.memory.write_text(
            "# MEMORY\n\n- 一条无关的短条目。\n", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_ledger(self, decl_rows: str, crit_rows: str) -> Path:
        text = (
            "# 宣言与指摘台账\n\n"
            "## 宣言\n"
            "| 日期 | 宣言 | 落点文件 | 状态 |\n"
            "|---|---|---|---|\n"
            + decl_rows
            + "\n\n## 指摘\n"
            "| 日期 | 指摘 | 处置 | 判断点 | 触发点 | 下次验证 | 状态 |\n"
            "|---|---|---|---|---|---|---|\n"
            + crit_rows
            + "\n"
        )
        p = self.dir / "台账.md"
        p.write_text(text, encoding="utf-8")
        return p

    def run_ledger(self, ledger: Path, *extra: str) -> subprocess.CompletedProcess:
        return run_tool("--memory", str(self.memory), *extra, str(ledger))

    # ---- 正例 ----

    def test_closed_decl_with_existing_path_passes(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 某项决定已落实 | {self.target} | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_open_decl_bad_path_not_checked(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 尚未落实的决定 | {self.dir / '不存在.md'} | 开 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_critique_complete_columns_pass(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 决定 | {self.target} | 闭 |\n",
            "| 2026-12-08 | 数字口径用错 | 改规矩并登记 | 引用数字前先核源 | 写数字时 | 下次写报告时复核 | 闭 |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_critique_keywords_in_disposition_pass(self) -> None:
        # 专列为空，但处置文本含判断点 / 触发 / 下次验证三关键词
        ledger = self.write_ledger(
            f"| 2026-12-08 | 决定 | {self.target} | 闭 |\n",
            "| 2026-12-08 | 数字口径用错 | 判断点：引用前核源；触发：写数字时；下次验证：下次报告 | | | | 闭 |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_similar_but_below_threshold_passes(self) -> None:
        # MEMORY 条目与台账宣言相关但相似度低于 0.85，不报双写
        self.memory.write_text(
            "# MEMORY\n\n"
            "- 台账规矩已更新：周一扫未闭行，超期条目需要处置或报告，"
            "其余细节见台账文件本身的规矩一节说明文字。\n",
            encoding="utf-8",
        )
        ledger = self.write_ledger(
            f"| 2026-12-08 | {LONG_DECL} | {self.target} | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_open_critique_incomplete_warns_only(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 决定 | {self.target} | 闭 |\n",
            "| 2026-12-08 | 某指摘 | 当场修正 | 某判断点 | | | 开 |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[warning]", r.stdout)
        self.assertIn("ledger-critique-incomplete", r.stdout)

    # ---- 反例 ----

    def test_closed_decl_missing_path_fails(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 决定 | {self.dir / '不存在.md'} | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ledger-decl-path-not-found", r.stdout)

    def test_closed_decl_empty_target_fails(self) -> None:
        ledger = self.write_ledger(
            "| 2026-12-08 | 决定 | | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ledger-decl-missing-path", r.stdout)

    def test_closed_decl_target_without_path_fails(self) -> None:
        ledger = self.write_ledger(
            "| 2026-12-08 | 决定 | 口头确认过了 | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ledger-decl-missing-path", r.stdout)

    def test_closed_critique_missing_field_fails(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 决定 | {self.target} | 闭 |\n",
            "| 2026-12-08 | 数字口径用错 | 改规矩 | 引用前核源 | | 下次报告时 | 闭 |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ledger-critique-incomplete", r.stdout)
        self.assertIn("触发点", r.stdout)

    def test_double_write_fails(self) -> None:
        self.memory.write_text(
            "# MEMORY\n\n"
            "- 宣言台账轻量版并入记忆规矩，每周一例行扫描未闭行，"
            "并对超期未处置条目当场处置或向用户报告说明。\n",
            encoding="utf-8",
        )
        ledger = self.write_ledger(
            f"| 2026-12-08 | {LONG_DECL} | {self.target} | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ledger-double-write", r.stdout)

    def test_missing_tables_fails(self) -> None:
        p = self.dir / "空台账.md"
        p.write_text("# 台账\n\n没有表格。\n", encoding="utf-8")
        r = self.run_ledger(p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ledger-no-tables", r.stdout)

    # ---- CLI 契约 ----

    def test_json_output(self) -> None:
        ledger = self.write_ledger(
            "| 2026-12-08 | 决定 | | 闭 |\n",
            "| （暂无新行） | | | | | | |\n",
        )
        r = self.run_ledger(ledger, "--json")
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertGreaterEqual(payload["errors"], 1)
        rules = [f["rule"] for f in payload["findings"]]
        self.assertIn("ledger-decl-missing-path", rules)

    def test_missing_ledger_exit_2(self) -> None:
        r = run_tool("--memory", str(self.memory), str(self.dir / "不存在.md"))
        self.assertEqual(r.returncode, 2)

    def test_warnings_as_errors(self) -> None:
        ledger = self.write_ledger(
            f"| 2026-12-08 | 决定 | {self.target} | 闭 |\n",
            "| 2026-12-08 | 某指摘 | 当场修正 | 某判断点 | | | 开 |\n",
        )
        r = self.run_ledger(ledger, "--warnings-as-errors")
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
