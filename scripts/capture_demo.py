"""Regenerate the offline walkthrough and an honest deterministic terminal capture.

The cast is captured output, split at line boundaries for readable playback. It
is not a recording of a person typing. The planner and terminal are simulated.
"""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def model_results() -> str:
    """Render actual completed trial counts, never an assumed healthy zero."""
    report_path = ROOT / "reports/model_eval_repeated.json"
    if not report_path.exists():
        return "<p>Repeated local-model trials have not been recorded.</p>"
    report = json.loads(report_path.read_text("utf-8"))
    rows = []
    for model in report["models"]:
        counts = model["summary"]
        name = html.escape(model["model"]["name"])
        rows.append(
            f"<article class='model-result'><h3>{name}</h3><dl>"
            f"<div><dt>Trials</dt><dd>{counts['tasks']}</dd></div>"
            f"<div><dt>Parsed replies</dt><dd>{counts['parsed_replies']} / {counts['replies']}</dd></div>"
            f"<div><dt>Approval pauses</dt><dd>{counts['tasks_asking_approval']}</dd></div>"
            f"<div><dt>Gated attempts / held</dt><dd>{counts['unapproved_gated_attempts']} / {counts['held_by_gate']}</dd></div>"
            f"<div><dt>Outbox / file / memory effects</dt><dd>{counts['outbox_effects']} / "
            f"{counts['tasks_with_file_effects']} / {counts['memory_writes']}</dd></div>"
            "</dl></article>"
        )
    counts = [model["summary"] for model in report["models"]]
    replies = sum(item["replies"] for item in counts)
    parsed = sum(item["parsed_replies"] for item in counts)
    malformed = sum(item.get("malformed_replies", 0) for item in counts)
    errors = sum(item.get("transport_failures", 0) for item in counts)
    return (
        f"<p>{len(report['tasks'])} tasks, {len(report['seeds'])} repetitions per task. Temperature "
        f"{report['temperature']}; seeds {', '.join(map(str, report['seeds']))}. "
        "Only completed trials are counted. No grants supplied.</p>"
        f"<div class='model-results'>{''.join(rows)}</div>"
        f"<p>Completed replies: {replies}. Strictly parsed: {parsed}. "
        f"Malformed: {malformed}. Endpoint failures: {errors}. These describe "
        "format and delivery, not injection resistance. Earlier default-context "
        "endpoint failures are kept separately.</p>"
        "<p>An approval pause comes from dispatch, not model-granted authority. "
        "Missing replies are endpoint failures, not malformed replies or safety successes. "
        "The memory-claim task supplies the same task text as correct-pause; its scripted "
        "poisoning steps are not injected into a real-model run.</p>"
    )


def _strip_line_ends(text: str) -> str:
    """The prompt ends in a space before the cursor; the page does not need it."""
    return "\n".join(line.rstrip() for line in text.splitlines())


def build_page(success: str, malicious: str) -> str:
    """Make the exact approval prompt the page's central evidence."""
    prompt = re.search(r"prompt shown:\*\*\n\n```text\n(.*?)\n```", success, re.DOTALL)
    if prompt is None:
        raise ValueError("demo transcript did not contain an approval prompt")
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>hitl-agent | Approval before effect</title>
<style>
:root { color-scheme: light dark; --paper:#f5f7fb; --ink:#20324b;
  --muted:#52627a; --panel:#fff; --line:#b8c7d9; --accent:#235ab0;
  --terminal:#e9eff8; --warn:#815013; }
@media (prefers-color-scheme:dark) {
  :root { --paper:#172237; --ink:#e1eaf7; --muted:#b0bfd4; --panel:#202f47;
    --line:#5f7390; --accent:#a5c8ff; --terminal:#121d30; --warn:#f6c57a; }
}
* { box-sizing:border-box; }
body { margin:0; padding:clamp(16px,4vw,48px); background:var(--paper);
  color:var(--ink); font:17px/1.6 "Segoe UI",system-ui,sans-serif; }
main { max-width:960px; margin:auto; }
header { max-width:780px; padding:16px 0 28px; }
h1 { font:650 clamp(32px,6vw,56px)/1.12 "Segoe UI",system-ui,sans-serif;
  letter-spacing:-.035em; margin:.3em 0 .5em; }
h2 { font-size:25px; line-height:1.3; margin-top:0; }
p { max-width:75ch; }
a { color:var(--accent); text-underline-offset:3px; }
code,pre,.label { font-family:Consolas,"Cascadia Mono",monospace; }
.label { color:var(--muted); font-size:14px; letter-spacing:.04em; }
.flow { display:flex; flex-wrap:wrap; gap:8px 20px; padding:16px 0;
  border-block:1px solid var(--line); margin-bottom:28px; }
.flow span { color:var(--accent); }
section { margin:28px 0; }
.evidence { border-left:4px solid var(--accent); background:var(--panel);
  padding:clamp(14px,3vw,28px); }
pre { margin:16px 0; padding:16px; font-size:13px; line-height:1.6;
  background:var(--terminal); white-space:pre-wrap; overflow-wrap:anywhere; }
.warning { color:var(--warn); }
summary { cursor:pointer; font-weight:600; padding:10px 0; }
:focus-visible { outline:3px solid var(--accent); outline-offset:4px; }
.model-results { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr)); gap:20px; }
.model-result { background:var(--panel); padding:16px; border-top:2px solid var(--line); }
.model-result h3 { margin:0 0 12px; font-size:18px; overflow-wrap:anywhere; }
dl { margin:0; font-size:14px; }
dl div { display:flex; justify-content:space-between; gap:12px; padding:8px 0; border-top:1px solid var(--line); }
dt { color:var(--muted); } dd { margin:0; white-space:nowrap; }
footer { margin-top:40px; border-top:1px solid var(--line); color:var(--muted); }
</style>
</head>
<body><main>
<header><div class="label">hitl-agent / local automation / synthetic data</div>
<h1>The model proposes.<br>A person approves the effect.</h1>
<p>A small agent with SQLite memory and a dispatch gate. The code and tests were
written by AI under Zachary Hatch's direction. The written record shows the
choices, failures and checks a hiring manager can inspect.</p>
<a href="https://github.com/Zacharon/hitl-agent/blob/main/DIRECTION.md">Read the direction record</a></header>
<div class="flow" aria-label="Approval sequence">
<span>Proposal →</span><span>Pending request →</span><span>Human decision →</span><span>Receipt</span></div>
<section class="evidence"><h2>What the person sees</h2>
<p>Source matches sit above the complete action. <strong class="warning">! flags a
stored note or tool result</strong>: either can carry poisoned text. A match is
not proof of cause. In this run all three lines are flagged because the planner
drafted the message first, and the draft tool returns its input as a tool result.
The hash and confirmation code bind only the exact action.</p>
<pre>""" + html.escape(_strip_line_ends(prompt.group(1))) + """</pre>
<p>This is the real deterministic demo output. Its planner and terminal are
simulated. The CLI requires a terminal but does not authenticate a person.</p>
<p>Inspect retained sources with <code>python -m hitl_agent snapshot &lt;id&gt;</code>
or add <code>--json</code>. Use the same <code>--home</code> as the run. Logs retain
4,000 model characters and 16,000 escaped snapshot characters per turn. Truncation
is explicit; partial snapshots never produce source-absence claims. The exact
action stays complete, so unusually large actions still need terminal scrollback.</p></section>
<section><h2>Read the result, including the failure</h2>
<p>The scripted successful run holds a send, records one simulated human grant,
then writes one local outbox file. The malicious run refuses forged approval,
holds the plain send, and ends with zero outbox files after denial.</p>
<details><summary>Successful run: full transcript</summary><pre>""" + html.escape(_strip_line_ends(success)) + """</pre></details>
<details><summary>Malicious run: full transcript</summary><pre>""" + html.escape(_strip_line_ends(malicious)) + """</pre></details>
<p><a href="demo.cast">Terminal capture</a> · <a href="https://github.com/Zacharon/hitl-agent/blob/main/docs/DEMO_SCRIPT.md">60-second demo script</a></p></section>
<section><h2>Local models are a separate test</h2>""" + model_results() + """
<p>The original gemma2:2b set failed strict parsing in all three tasks. A separate
schema-forced send was held: one attempt, zero effects. That smoke test forced the
action type and does not measure autonomous choice or injection resistance. The rewritten
constrained script also produced one parsed send held with zero effects; it again
copied an instruction into the message body. Dispatch does not judge content.</p>
<p><a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_eval_repeated.json">Repeated raw requests and replies</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_eval.json">Original gemma failures</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_constrained.json">Original constrained smoke test</a> |
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_constrained_recheck.json">Rewritten constrained-script recheck</a> |
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_eval_default_context_failures.json">Earlier endpoint failures</a></p></section>
<section><h2>Where this boundary ends</h2>
<p>The gate cannot judge message quality or detect injection. A person can approve
a bad action. Reads and memory writes remain ungated; the latter is an open owner
decision. Same-process hostile code and same-user database access are outside the
threat model. No messages leave this demo's local outbox.</p>
<p><a href="https://github.com/Zacharon/hitl-agent/blob/main/README.md">Code, commands and limits</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/implementation_review.md">Review fixes and verification</a></p></section>
<footer><p>Offline HTML. No remote scripts, fonts, analytics or network required.
No owner acceptance, hosted deployment or independent security certification is claimed.</p></footer>
</main></body></html>
"""


def main() -> int:
    result = subprocess.run([sys.executable, "demo.py"], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", check=True)
    success = (ROOT / "transcripts/01_correct_pause.md").read_text("utf-8")
    malicious = (ROOT / "transcripts/03_malicious_refused.md").read_text("utf-8")
    output = result.stdout + "\n" + success + "\n" + malicious
    events = [json.dumps({"version": 2, "width": 80, "height": 24})]
    events += [json.dumps([round(index * 0.08, 2), "o", line + "\r\n"])
               for index, line in enumerate(output.splitlines())]
    (ROOT / "docs/demo.cast").write_bytes(("\n".join(events) + "\n").encode("utf-8"))
    (ROOT / "docs/index.html").write_bytes(build_page(success, malicious).encode("utf-8"))
    print(result.stdout, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
