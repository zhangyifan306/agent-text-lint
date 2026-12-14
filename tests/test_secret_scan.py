"""secret_scan.py 自测：正例应通过（退出码 0），反例应报错（退出码 1）且输出脱敏。"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "secret_scan.py"

FAKE_OPENAI = "sk-" + "A1b2C3d4" * 3  # sk- + 24 字符
FAKE_GITHUB = "ghp_" + "Ab3dF6hJ9kL2mN5pQ8rS1tV4"  # ghp_ + 24 字符
FAKE_AWS = "AKIAIOSFODNN7EXAMPLE"  # AWS 文档示例键形态
FAKE_LONG_RANDOM = "Ab3dF6hJ9kL2mN5pQ8rS1tV4wX7yZ0Ab3dF6hJ9kL2mN5pQ"  # 47 字符混合
GIT_SHA = "0123456789abcdef0123456789abcdef01234567"  # 40 位小写十六进制


def run_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
    )


class SecretScanTest(unittest.TestCase):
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

    def test_clean_text_passes(self) -> None:
        p = self.write(
            "ok.txt",
            "普通文本，没有密钥。\napi_key 从环境变量读取，不写进文件。\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "")

    def test_git_sha_passes(self) -> None:
        p = self.write("sha.txt", f"提交 {GIT_SHA} 已合并。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_placeholder_assignment_passes(self) -> None:
        p = self.write("ph.py", 'api_key = "your-api-key-here"\n')
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_env_reference_passes(self) -> None:
        p = self.write("env.py", "api_key = os.environ['API_KEY']\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_short_value_passes(self) -> None:
        # 引号内值长 <8，不命中赋值形态
        p = self.write("short.py", 'token = "abc123"\n')
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # ---- 反例 ----

    def test_quoted_assignment_fails_and_masks(self) -> None:
        secret = "abcd1234efgh5678"
        p = self.write("bad1.py", f'api_key = "{secret}"\n')
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-assignment", r.stdout)
        self.assertIn("abcd***", r.stdout)
        self.assertNotIn(secret, r.stdout)

    def test_bare_assignment_fails(self) -> None:
        p = self.write("bad2.env", "API_KEY=zx9Qw8Er7Ty6Ui5Op4\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-assignment", r.stdout)
        self.assertNotIn("zx9Qw8Er7Ty6Ui5Op4", r.stdout)

    def test_openai_key_fails_and_masks(self) -> None:
        p = self.write("bad3.txt", f"密钥是 {FAKE_OPENAI}，勿外传。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-openai-key", r.stdout)
        self.assertNotIn(FAKE_OPENAI, r.stdout)

    def test_github_token_fails(self) -> None:
        p = self.write("bad4.txt", f"token: {FAKE_GITHUB}\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-github-token", r.stdout)
        self.assertNotIn(FAKE_GITHUB, r.stdout)

    def test_aws_key_fails(self) -> None:
        p = self.write("bad5.txt", f"aws key {FAKE_AWS}\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-aws-key", r.stdout)
        self.assertNotIn(FAKE_AWS, r.stdout)

    def test_private_key_fails(self) -> None:
        p = self.write(
            "bad6.pem",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIB...\n-----END RSA PRIVATE KEY-----\n",
        )
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-private-key", r.stdout)

    def test_long_random_fails(self) -> None:
        self.assertGreaterEqual(len(FAKE_LONG_RANDOM), 40)
        p = self.write("bad7.txt", f"随机串 {FAKE_LONG_RANDOM} 结束。\n")
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-long-random", r.stdout)
        self.assertNotIn(FAKE_LONG_RANDOM, r.stdout)

    def test_password_assignment_fails(self) -> None:
        p = self.write("bad8.py", 'password = "Tr0ub4dor&3x"\n')
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("secret-assignment", r.stdout)
        self.assertNotIn("Tr0ub4dor&3x", r.stdout)

    def test_single_report_per_secret(self) -> None:
        # sk- 密钥同时是赋值值：只报一条，不重复
        p = self.write("bad9.py", f'api_key = "{FAKE_OPENAI}"\n')
        r = run_tool(str(p))
        self.assertEqual(r.returncode, 1)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, r.stdout)

    # ---- CLI 契约 ----

    def test_json_output_masked(self) -> None:
        p = self.write("bad10.py", f'api_key = "{FAKE_OPENAI}"\n')
        r = run_tool("--json", str(p))
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["errors"], 1)
        self.assertNotIn(FAKE_OPENAI, r.stdout)
        self.assertIn("***", payload["findings"][0]["message"])

    def test_missing_file_exit_2(self) -> None:
        r = run_tool(str(self.dir / "不存在.txt"))
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
