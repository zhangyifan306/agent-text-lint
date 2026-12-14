"""skill_lint.py 自测：正例应通过（退出码 0），反例应报错（退出码 1）。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "skill_lint.py"

BOILERPLATE_A = (
    "- Use `muse.connector_search` to find other connectors and "
    "`muse.skill_search` to find related skills.\n"
)
BOILERPLATE_B = (
    "- If nothing here fits, look on the web for a maintained API or MCP server "
    "and set it up with [Custom Connectors and MCPs]"
    "(/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.\n"
)
REAL_CONNECTOR = (
    "- [Google Drive](/opt/hatch/connectors/google_drive/CONNECTOR.md) "
    "for finding the user's files.\n"
)

FRONTMATTER = "---\nname: demo-skill\ndescription: 演示技能，做演示用的事情。\n---\n\n"


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


class SkillLintTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_skill(self, content: str, subdir: str = "demo") -> Path:
        skill_dir = self.dir / subdir
        skill_dir.mkdir(parents=True, exist_ok=True)
        p = skill_dir / "SKILL.md"
        p.write_text(content, encoding="utf-8")
        return p

    # ---- 正例 ----

    def test_good_skill_passes(self) -> None:
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\n做事步骤。\n\n## Available connectors\n\n"
            + REAL_CONNECTOR
            + "\n"
            + BOILERPLATE_A
            + "\n"
            + BOILERPLATE_B
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    def test_no_connectors_section_passes(self) -> None:
        p = self.write_skill(FRONTMATTER + "# Demo\n\n只有正文，没有连接器节。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_directory_argument(self) -> None:
        p = self.write_skill(FRONTMATTER + "# Demo\n\n正文。\n")
        r = run_tool(str(p.parent))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # ---- 反例：connectors 样板节 ----

    def test_boilerplate_only_connectors_fails(self) -> None:
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\n## Available connectors\n\n"
            + BOILERPLATE_A
            + "\n"
            + BOILERPLATE_B
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill-connectors-boilerplate", r.stdout)

    def test_empty_connectors_section_fails(self) -> None:
        p = self.write_skill(
            FRONTMATTER + "# Demo\n\n## Available connectors\n\n## 其他\n\n正文。\n"
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill-connectors-boilerplate", r.stdout)

    # ---- 反例：frontmatter ----

    def test_missing_description_fails(self) -> None:
        p = self.write_skill("---\nname: demo-skill\n---\n\n# Demo\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill-frontmatter-description", r.stdout)

    def test_missing_name_fails(self) -> None:
        p = self.write_skill("---\ndescription: 只有描述。\n---\n\n# Demo\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill-frontmatter-name", r.stdout)

    def test_unclosed_frontmatter_fails(self) -> None:
        p = self.write_skill("---\nname: demo-skill\ndescription: 未闭合。\n\n# Demo\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill-frontmatter-malformed", r.stdout)

    def test_no_frontmatter_warns_not_fails(self) -> None:
        p = self.write_skill("# 旧格式技能\n\n正文，没有 frontmatter。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[warning]", r.stdout)
        self.assertIn("skill-frontmatter-missing", r.stdout)

    # ---- 代码镜像 ----

    def _write_helper(self, skill_dir: Path) -> None:
        scripts = skill_dir / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (scripts / "helper.py").write_text(
            "def collect_data(source):\n"
            "    return list(source)\n\n"
            "def render_report(rows):\n"
            "    return '\\n'.join(rows)\n",
            encoding="utf-8",
        )

    def test_code_mirror_warns(self) -> None:
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\n"
            + "先用 collect_data 采集数据。collect_data 会逐行读取，"
            + "collect_data 的结果再交给下一步处理。\n"
        )
        self._write_helper(p.parent)
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("skill-code-mirror", r.stdout)
        self.assertIn("collect_data", r.stdout)
        # render_report 只出现 0 次，不应被报
        self.assertNotIn("render_report", r.stdout)

    def test_code_mirror_warnings_as_errors(self) -> None:
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\n"
            + "collect_data 采集，collect_data 清洗，collect_data 输出。\n"
        )
        self._write_helper(p.parent)
        r = run_tool("--warnings-as-errors", str(p))
        self.assertEqual(r.returncode, 1)

    def test_code_block_mentions_not_counted(self) -> None:
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\n示例：\n\n```python\n"
            + "rows = collect_data(src)\n"
            + "rows = collect_data(src)\n"
            + "rows = collect_data(src)\n"
            + "```\n\n正文只提一次 collect_data。\n"
        )
        self._write_helper(p.parent)
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("skill-code-mirror", r.stdout)

    def test_short_common_name_not_mirrored(self) -> None:
        # 纯小写短函数名（read）与英文常用词重叠，不参与镜像判定
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\n"
            + "read the input, read the config, read the output, then read again.\n"
        )
        scripts = p.parent / "scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (scripts / "io.py").write_text(
            "def read(path):\n    return open(path).read()\n", encoding="utf-8"
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("skill-code-mirror", r.stdout)

    def test_no_code_files_no_mirror(self) -> None:
        p = self.write_skill(
            FRONTMATTER
            + "# Demo\n\ncollect_data collect_data collect_data，但没有代码文件。\n"
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("skill-code-mirror", r.stdout)

    # ---- CLI 契约 ----

    def test_json_output(self) -> None:
        p = self.write_skill("---\nname: demo-skill\n---\n\n# Demo\n")
        r = run_tool("--json", str(p))
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["errors"], 1)
        self.assertEqual(payload["warnings"], 0)
        self.assertEqual(payload["findings"][0]["severity"], "error")

    def test_missing_skill_exit_2(self) -> None:
        r = run_tool(str(self.dir / "不存在"))
        self.assertEqual(r.returncode, 2)

    # ---- 路由碰撞（--collision，阈值置信度降级） ----

    def test_collision_near_identical_descriptions_error(self) -> None:
        desc = "审查代码缺陷并验证修复：生成缺陷清单，逐条挂证据，冻结修复范围。"
        a = self.write_skill(
            f"---\nname: review-a\ndescription: {desc}\n---\n\n# A\n", "review-a"
        )
        b = self.write_skill(
            f"---\nname: review-b\ndescription: {desc}\n---\n\n# B\n", "review-b"
        )
        r = run_tool("--collision", str(a), str(b))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("skill-description-collision", r.stdout)
        self.assertIn("置信度降级", r.stdout)

    def test_collision_distinct_descriptions_pass(self) -> None:
        a = self.write_skill(
            "---\nname: cook\ndescription: 规划一周菜谱与采购清单，按口味和预算配餐。\n---\n\n# A\n",
            "cook",
        )
        b = self.write_skill(
            "---\nname: deploy\ndescription: 把服务部署到云服务器并做健康检查与回滚。\n---\n\n# B\n",
            "deploy",
        )
        r = run_tool("--collision", str(a), str(b))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("skill-description-collision", r.stdout)

    def test_collision_same_name_mirror_skipped(self) -> None:
        desc = "审查代码缺陷并验证修复：生成缺陷清单，逐条挂证据。"
        a = self.write_skill(
            f"---\nname: same-skill\ndescription: {desc}\n---\n\n# A\n", "mirror-a"
        )
        b = self.write_skill(
            f"---\nname: same-skill\ndescription: {desc}\n---\n\n# B\n", "mirror-b"
        )
        r = run_tool("--collision", str(a), str(b))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("skill-description-collision", r.stdout)


if __name__ == "__main__":
    unittest.main()
