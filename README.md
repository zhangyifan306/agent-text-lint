# agent-text-lint

Machine-checkable text discipline for multi-agent workflows. Nine zero-dependency Python tools (standard library only, Python 3.10+) that turn written working rules — the kind you give LLM agents and then watch them forget — into lint checks with file/line/rule output and a fix hint on every finding.

Born in a real multi-agent setup where several coding agents share ledgers, briefs, skill files and memory notes. Every rule here exists because its absence caused a concrete failure: a retired figure quoted as current, a brief a subagent could not execute, a secret pasted into a deliverable, a decision ledger claiming a landing spot that does not exist.

中文简介：把多 agent 协作的文字规矩变成可机检的 lint——交付文件、派活简报、技能文件、台账、记忆新鲜度、密钥形态，九个纯标准库工具，194 个测试。规则来自真实翻车：退休数字复活、简报不可执行、密钥进交付物、台账落点不存在。

## Tools

| Tool | Checks |
|---|---|
| `deliverable_lint.py` | Deliverables before hand-off: bare placeholders (TODO/TBD/), AI meta-talk phrases, retired figures quoted without a pre-fix marker, missing dissent-review / return-field / confidence sections |
| `brief_lint.py` | Subagent task briefs: goal/boundary/done-criteria/stop-condition present, context pointers reachable, step→verify pairs, precise-edit boundaries |
| `dispatch_lint.py` | Dispatch discipline ledger: channel concurrency, oversized diffs, hidden-window rules for interactive tasks |
| `skill_lint.py` | `SKILL.md` files: frontmatter, trigger wording, name collisions across a skill set (`--collision`) |
| `ledger_check.py` | Decision/declaration ledgers: closed items must point at files that exist, critique dispositions need judgment/trigger/next-verification fields, no double-writing ledger content into memory files |
| `staleness_check.py` | Memory/status freshness: stale status boards, superseded terms (configurable via `retired_terms.json`), undated claims |
| `secret_scan.py` | Secret shapes in text: AWS keys, private keys, hardcoded credential assignments, long random strings |
| `floor_guard.py` | Minimum-bar guard for rule files: required sections present before a ruleset ships |
| `memory_write_gate.py` | Memory entries must carry source grade + date; inferences may not use conclusion wording; retired terms blocked |

Plus `hooks/pre-commit.py`, an optional gate that runs the test suite, `secret_scan` over staged content, and `ledger_check`.

## Install

No dependencies. Clone and run:

```bash
git clone <this-repo>
cd agent-text-lint
python3 deliverable_lint.py path/to/report.md
```

Or install the console scripts with pip:

```bash
pip install .
agent-deliverable-lint path/to/report.md
```

## Usage

All tools share one CLI shape: file paths as positional arguments, `--json` for machine-readable output, `--warnings-as-errors` to promote warnings.

```bash
python3 deliverable_lint.py report.md
python3 brief_lint.py brief.md
python3 secret_scan.py notes.md draft.py
python3 skill_lint.py --collision skills/*/SKILL.md
python3 ledger_check.py --memory MEMORY.md ledger.md
python3 staleness_check.py STATUS.md
```

Output is one finding per line: `file:line:rule:message → 修复：fix`. Exit codes: `0` clean, `1` errors found, `2` usage/IO error. Warnings do not fail the run unless `--warnings-as-errors` is given.

## Configuration

- `retired_terms.json` — your own superseded figures/phrases for `staleness_check.py` and `memory_write_gate.py`. The shipped file contains synthetic examples; replace them.
- Phrase tables (AI meta-talk, placeholders, fix hints) are constants at the top of each tool; edit them to match your house rules.

## Tests

```bash
python3 -m unittest discover -s tests # 194 tests
```

Note: `tests/test_secret_scan.py` contains synthetic fake credentials as fixtures; `secret_scan.py` correctly flags them. They are not real secrets.

## License

MIT. See [LICENSE](LICENSE).
