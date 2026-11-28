# Architecture and decisions

This map describes the 43 tracked paths at `ddb95ecb775b74067f080c0c7395bfab83964a11`. [DIRECTION.md](../DIRECTION.md) holds the original brief, technology decisions and dated verification. [Progress](architecture_progress.md) tracks this worktree. The canonical `improve/approval-provenance-demo` checkout at `8244ff1ed7e7320c6fbafa193a00d22573191f79` is twelve descendant commits ahead, with 61 tracked paths. Its provenance, static walkthrough and model evidence are a separate candidate. See the [optimization pool](architecture_pool.md) for the exact integration holds.

## Requirements and authority

- A synthetic local assistant can read and draft freely in its sandbox. A tool that writes or emits a simulated effect requires a human decision on that exact tool and arguments. Unknown or misdeclared tools take the gated path. Malformed planner output stops the run.
- The human approval channel displays the exact action and a hash-derived confirmation code on an interactive terminal. Model text, confidence and stored notes convey zero authority. The terminal check establishes interactivity and the local actor label remains unauthenticated.
- Approval binds one run, one canonical action and one use. Requests expire after 86,400 seconds, grants after 600 seconds. A changed gated action invalidates open decisions for the previous action. `deny` can revoke any pending request or unused grant. A claim bounds the revocation window. Its 30-second lease supports recovery.
- SQLite owns state and audit evidence. A local outbox file represents a send, keyed by the approval ID. A local workspace file represents a write. Repeating a claimed write can overwrite a later edit. Filesystem effects have a distinct commit boundary from SQLite.
- `remember` writes untrusted notes through the orchestrator. Its policy is an explicit owner decision on the candidate. Keep the present behavior and preserve the separation from approval.

## Runtime module map

| Module | Responsibility and outgoing dependencies |
|---|---|
| `hitl_agent/__init__.py` | Package marker. |
| `hitl_agent/__main__.py` | Process entry point delegates to `cli.main` and returns its exit status. |
| `hitl_agent/cli.py` | Argument parsing, JSON and terminal rendering, error translation and environment teardown. Calls `core` and supplies `human.TTYConsole` only for approval. |
| `hitl_agent/core.py` | Shared application commands for CLI and demo. Composes store, sandbox, tools, planner, orchestrator and human channel. Owns fixture seeding, home selection, resume preflight and text projections. |
| `hitl_agent/actions.py` | Planner wire-format parser and `ToolCall`, `Remember`, `Finish` domain types. Standard library only. Retains unexpected tool fields for the gate to refuse on the record. |
| `hitl_agent/canonical.py` | Canonical JSON, SHA-256 action identity, confirmation code, escaped action rendering and argument summaries. Shared by core, gate, human and demo. |
| `hitl_agent/orchestrator.py` | Runs up to 16 steps per advance. Reads store context, calls `Planner`, parses actions, dispatches tools through `Gate` and records outcomes. Owns run state and untrusted memory writes. |
| `hitl_agent/gate.py` | Sole production handler dispatcher. Coordinates `actions`, `canonical`, `tools`, `sandbox` and transactional `store` transitions. Owns fail-closed effect classification, approval reuse and invalidation, claim, retry and effect receipts. |
| `hitl_agent/human.py` | Interactive confirmation, denial and unused-grant revocation. Uses `canonical`, `store` and the grant TTL from `gate`. Sole application caller of `Store.human_grant`. |
| `hitl_agent/store.py` | SQLite connection, schema, typed approval rows, queries and immediate write transactions. Owns runs, observations, memory facts, approvals, receipts, the single-action partial index and append-only receipt triggers. |
| `hitl_agent/tools.py` | Tool declaration, argument validation and effect adapters. `read_file`, `search_notes` and `draft_message` return data. `write_file` and `send_message` require an effect key. Owns atomic byte writes and depends on `Sandbox`. |
| `hitl_agent/sandbox.py` | Cross-platform relative path validation and containment. Resolves paths under the workspace root. |
| `hitl_agent/planner.py` | Planner protocol, scripted action helpers and observation-derived replay position. Reads fixture directives only in the explicit scripted scenario. |
| `hitl_agent/scenarios.py` | Seven scenario definitions, tasks and seeded synthetic files. Uses scripted planner helpers. |
| `hitl_agent/llm.py` | Optional standard-library chat-completions adapter. Reads its explicit environment config, builds a prompt from the default tool registry and maps transport errors into `PlannerError`. The returned text crosses the same parser and gate as the scripted planner. |

The Python import graph has no cycles in the package. `cli` and `core` point inward toward application capabilities. The planner and tools have no import path back to the human channel. `human → gate` imports a timing constant and couples two policy classes without creating a cycle. Runtime feedback goes from tool results through observations to the next planner turn. Observation text stays outside the grant decision.

## Entry points, state and contract

| Surface | Contract and state owner |
|---|---|
| `python -m hitl_agent` | `run`, `resume`, `pending`, `approve`, `deny`, `receipts`. Text and `--json` share `core.CommandResult`. Exit codes are 0 for success or pause, 2 for usage or lookup errors, 3 for stopped runs and 4 for a refused decision. Prompt output goes to stderr. |
| Planner input and output | Context is task, untrusted facts and prior non-model observations. The output is one strict JSON action capped at 64,000 characters. `orchestrator` retains up to 4,000 characters of raw output per turn. The LLM adapter makes one HTTP request per turn and stops on transport errors. |
| Home and configuration | `--home` takes priority over `HITL_HOME`, then `./hitl_home`. `Env` creates `agent.db`, `workspace/` and `outbox/`. The optional `llm` planner reads `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` and `LLM_TIMEOUT_SECONDS`; its default timeout is 120 seconds. There is no cache service. |
| Approval persistence | `Store` binds the run, canonical hash, action payload, status and expiry. `human` grants with a transactional compare-and-set and writes the approval receipt and decision observation together. `gate` claims before a keyed effect and commits consumption, result and receipt together. |
| Observability | Observations are planner context and recorded diagnostic data. Receipts are the ordered, append-only audit view with actor, tool, summarized arguments, action hash, approval ID and outcome. The local database is trusted within the stated demo boundary. |
| User interface | Terminal interaction and generated Markdown transcripts. The assigned base has no web UI or remote API. The candidate adds a static walkthrough and read-only `snapshot` text and JSON. |

## Tooling, tests and repository records

| Tracked module or file set | Responsibility and callers |
|---|---|
| `demo.py` | Synthetic end-to-end runner and transcript renderer. Calls `core`, uses `canonical.confirmation_code` and contains its own simulated console. Used by README, `make demo`, CI, `tests/test_demo.py` and the newer candidate's capture script. |
| `scripts/numbers.py` | Runs discovery, reads committed summary and mutation reports, imports registry and policy constants, and generates or checks the README numbers. Called from README and CI. |
| `scripts/mutation_check.py` | Test-only isolated source copies and targeted validation commands. Owns `reports/mutation_check.json`; a report describes the revision where it was generated. |
| `scripts/windows_console_check.py` | Optional Windows pseudoconsole smoke check. Calls real CLI from a temp home and requires the optional `pywinpty` package. |
| `tests/__init__.py`, `tests/helpers.py` | Discovery package and shared temp homes, clocks, fake terminal, inert payloads and outbox assertions. |
| `tests/test_architecture.py`, `tests/test_units.py` | AST/source boundary rules and parsing, canonicalization and containment tests. |
| `tests/test_gate.py`, `tests/test_human.py` | Approval class, binding, expiry, replay, concurrent claims, failure and crash recovery, audit atomicity, confirmation and revocation. Human tests include process pipe and platform-specific terminal checks. |
| `tests/test_scenarios.py`, `tests/test_demo.py` | Scripted flows, CLI process recovery, deterministic transcript artifacts and demo invariants. |
| `tests/test_llm.py`, `tests/test_negative_control.py` | Loopback fake HTTP endpoint contracts and the existing in-process synthetic negative control for the outbox detector. |
| `.github/workflows/ci.yml`, `Makefile`, `requirements.txt` | CI matrix, local demo/test aliases and standard-library dependency policy. CI runs discovery, demo output drift and README counts. |
| `.gitattributes`, `.gitignore`, `LICENSE` | LF normalization for repeatable transcript bytes, local generated-state exclusions and licensing. |
| `README.md`, `DIRECTION.md`, `reports/live_model_check.md`, `reports/mutation_check.json`, `transcripts/` | Public-facing usage, prior decisions and reviews, historical model and mutation evidence, and four generated outputs. |

## Candidate inventory beyond the assigned base

These 18 additions explain the coverage difference. Their roles come from the candidate's tree and project records. Their runtime behavior remains unverified in this worktree.

| New candidate paths | Role |
|---|---|
| `hitl_agent/provenance.py` | Bounded proposal source snapshots, source status and prompt/CLI evidence formatting. The candidate integrates it through core, CLI, human confirmation, orchestrator, gate and store. |
| `docs/DEMO_SCRIPT.md`, `docs/demo.cast`, `docs/index.html` | Walkthrough directions, terminal capture and standalone browser presentation. |
| `scripts/capture_demo.py` | Runs the demo and builds walkthrough material. |
| `scripts/ollama_local.py`, `scripts/model_eval.py`, `scripts/model_constrained.py` | Local model identity checks, repeated autonomous evaluation and a separate constrained evaluation. |
| `tests/test_docs.py`, `tests/test_model_eval.py`, `tests/test_provenance.py` | Separate coverage for walkthrough, evaluation harness and proposal-time evidence. |
| `reports/implementation_review.md`, `reports/implementation_session.md` | Candidate implementation, verification and historical reviewer records. |
| `reports/model_constrained.json`, `reports/model_constrained_recheck.json`, `reports/model_eval.json`, `reports/model_eval_default_context_failures.json`, `reports/model_eval_repeated.json` | Candidate evidence for distinct model runs and failure classes. |

## Decision 1. Validate the demo before replacing its evidence

`demo.run_demo` used to own generation, output writes and validation in that order. The failure probe exercised `demo.main` with a synthetic failed invariant and a pre-existing artifact. Exit 1 was correct, but the file was overwritten and other files were created. The same path serves `python demo.py`, `make demo`, CI, test generation and the candidate capture script. The affected demo and test files have identical bytes on the base and the candidate.

| Option | Decision |
|---|---|
| Delete demo output writing or make generation CLI-only | Reject. The callable output and scripted CLI are both used, and committed transcript reproduction is a project requirement. |
| Write to a staging directory and replace an entire destination | Reject for this batch. Replacing arbitrary existing directories adds platform and ownership hazards and would require a policy for unrelated contents. |
| Build three transcript strings and the summary, validate, then create the destination and write | Adopt. The fixtures are bounded. It protects prior evidence on validation or scene-generation failure and keeps success artifacts byte-identical. |

The callable still returns `(summary, problems)`. `--out`, `--json`, successful text and report names remain compatible. The failing text path reports the failed invariant without claiming files were written. The change does not make a group of four filesystem writes atomic after validation. A write error may still leave partial output.

## Decisions reserved for the candidate

- Keep the standard-library CLI/SQLite architecture. Moving to a web interface, agent framework, server database or separate approval identity service would add dependencies and change the scope and trust model. The scripted fixture path and current receipts already serve the assigned demo.
- Retain `pending` and `receipts` CLI semantics in this batch. The assigned base opens `Env` and initializes SQLite even on inspection. The candidate's `snapshot` has its own read-only path. Consolidating inspection would need a decision on missing homes and schema compatibility, plus tests on the candidate.
- Retain the existing validation layers. `validate_args` rejects malformed tool arguments early and the effect adapters resolve a path at use. `human` verifies the displayed action's hash, `store` binds the grant transactionally, and `gate` checks that the executing payload matches. Removing these checks would change different stages of the defense.
- `DemoHuman` and the test-only `FakeConsole` both implement `Console`. Their call sites differ in transcript recording, newline behavior and assertions. Sharing either implementation with production would blur the simulation boundary. No consolidation is warranted.
