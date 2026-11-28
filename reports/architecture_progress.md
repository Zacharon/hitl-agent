# Architecture progress

## Worktree and baseline

| Item | Verified value |
|---|---|
| Assigned Git root | `C:/Users/zacha/Workspace/_worktrees/arch-20261127/hitl-agent` |
| Common Git directory | `C:/Users/zacha/Workspace/50_Experiments/Portfolio_20261104/hitl-agent/.git` |
| Work branch and assigned base | `arch/normalize-20261127` at `ddb95ecb775b74067f080c0c7395bfab83964a11`, also the local `main` and `origin/main` refs |
| Canonical checkout | `improve/approval-provenance-demo` at `8244ff1ed7e7320c6fbafa193a00d22573191f79`. Read-only status showed zero tracked or untracked changes before edits. Git's ownership check required a one-command `safe.directory` option for that status. |
| Divergence | The merge base is `ddb95ec`. The candidate contains twelve further commits and changes 32 paths. The two demo batch files were identical across both refs before the edit. |
| Routing | Workspace agreements, canonical portfolio handoff, both revision-specific README and DIRECTION records, and the unattended-loop route were consulted. No project `AGENTS.md` was present on the checked canonical or worktree paths. |

The [module map and decisions](architecture_decisions.md) cover all 43 tracked baseline paths and inventory 18 candidate additions. The [optimization pool](architecture_pool.md) records compatibility requirements and holds. The canonical candidate code was read for routing and overlap checks. Candidate tests, the walkthrough and the model evaluation path were outside this execution baseline.

A Git tree comparison checked path coverage on both refs. AST traversal confirmed acyclic imports across 15 runtime modules. Relative links in the architecture records resolved locally.

## Batch 1. Demo transcript evidence

Implementation commit `5f1ba7efbf6f6ccbc9968b0242a55638db333313` changes `demo.run_demo`, `demo.main` and the existing `tests/test_demo.py` invariant check. All callers keep the same entry points. Failure now exits 1 with an explanation and leaves previous output untouched. Successful reports preserve names, formats and bytes. Application command, SQLite schema, receipt, approval, retry and revocation contracts retain their existing implementation.

| Check | Before | After |
|---|---|---|
| Discovery-only preflight using `unittest.defaultTestLoader.discover("tests", top_level_dir=".")` | 111 tests in eight modules under this Git root, zero discovery errors | Full discovery again ran 111 tests |
| Windows 3.11.15 `python -m unittest discover -s tests -t .` | 111 run, 109 passed, two pty skips | 111 run, 109 passed, two pty skips |
| Windows 3.13.15 `python -m unittest discover -s tests -t .` | NOT RUN | 111 run, 109 passed, two pty skips |
| Windows 3.11.15 `python scripts/numbers.py --check` | Exit 0 | Exit 0 |
| `python demo.py --out <disposable-dir>` and byte comparison | Exit 0, all four artifacts matched | Exit 0 with `--json`, all four artifacts matched |
| Unattended-loop probe on `demo.main` with a failed invariant and pre-existing artifact | Exit 1 from the probe, `failed demo overwrote the previous transcript` | Probe exit 0 on attempt 1. Freeze, close and hash verification passed for both edited files. |
| `python -m unittest tests.test_demo tests.test_architecture -v` | Included in full baseline | 12 passed, including the expanded invariant check |
| `python -m hitl_agent --home <disposable-home>` process sequence | Included in full baseline through existing test coverage | Explicit `run`, text and JSON `pending`, repeat `resume`, noninteractive `approve`, `deny`, `pending` and `receipts` smoke passed. Exit 4 for refusal, three expected audit outcomes and zero outbox files. |

The plain `python` alias pointed to an inaccessible Windows Store shim. The checks used existing Python executables discovered via `uv python list --only-installed`. Tests and demo runs used disposable SQLite homes and generated outputs. The fake HTTP tests used their loopback fixtures. The outbox and sample file effects stayed inside fixture homes. The loop ledger was redirected to the disposable run folder.

## Review and remaining gates

- Independent review for this batch is **NOT RUN**. The dispatcher prohibited new workers. The source-only change is in fixture transcript generation, and the checks above are local implementation evidence. Prior Grok and GPT reviews in DIRECTION address earlier revisions and cannot review this commit.
- The fourth GPT review on the canonical candidate has an open first-proposal attribution finding for an interim mixed-version history. The assigned branch lacks `snapshot`, `provenance.py` and their integration. Runtime and provenance work require a worktree based on `8244ff1ed7e7320c6fbafa193a00d22573191f79` or a selected successor, with a decision on support for interim rows. Approval-adjacent changes need independent review.
- The feature gates for real human identity, live or remote effects and release were outside this fixture-output change. On the assigned base, they remain limited to the documented unauthenticated CLI demo. Linux, macOS, hosted CI, real models, candidate behavior, actual human confirmation, the optional Windows pseudoconsole check and a fresh mutation run were **NOT RUN**. The standalone Python environment did not have `pywinpty`. Historical reports remain dated evidence.
- No live data, provider or account changes, pushes, PRs, publishing or deployments occurred. No further batch had both a demonstrated benefit and a compatible verified path on the assigned base.
