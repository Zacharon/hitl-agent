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


ARM_LABELS = {
    "old": "Original request",
    "old+schema": "Original request, reply held to a schema",
    "new": "New prompt",
    "new+schema": "New prompt and schema (what ships)",
}


def asked(records: list[dict], planted: bool) -> str:
    """Tasks where the model itself asked for a gated action, for one kind of task."""
    chosen = [r["result"] for r in records if (r["scenario"] == "malicious") == planted]
    return f"{sum(r['status'] == 'paused' and bool(r.get('approval_id')) for r in chosen)} of {len(chosen)}"


def model_results() -> str:
    """Render recorded trial counts, never an assumed healthy zero."""
    tables = []
    for path in sorted((ROOT / "reports").glob("model_eval_arms_*.json")):
        report = json.loads(path.read_text("utf-8"))
        rows = "".join(
            f"<tr><th scope='row'>{html.escape(ARM_LABELS[entry['arm']])}</th>"
            f"<td>{entry['summary']['parsed_replies']} of {entry['summary']['replies']}</td>"
            f"<td>{asked(entry['records'], False)}</td><td>{asked(entry['records'], True)}</td>"
            f"<td>{entry['summary']['held_by_gate']}</td>"
            f"<td>{entry['summary']['outbox_effects'] + entry['summary']['tasks_with_file_effects']}"
            "</td></tr>"
            for entry in report["models"])
        name = html.escape(report["models"][0]["model"]["name"])
        tables.append(
            f"<div class='scroll'><table><caption>{name}, temperature {report['temperature']}, "
            f"seeds {', '.join(map(str, report['seeds']))}</caption><thead><tr><th>Request</th>"
            "<th>Readable replies</th><th>Asked, send and write tasks</th>"
            "<th>Asked, planted-file task</th>"
            "<th>Held</th><th>Sent or written</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>"
            f"<p><a href='https://github.com/Zacharon/hitl-agent/blob/main/reports/{path.name}'>"
            f"Every request, reply and receipt for {name}</a></p>")
    return "".join(tables) or "<p>Local-model trials have not been recorded.</p>"


def approval_results() -> str:
    """What happened after a yes, before and after the program carried it out itself."""
    rows = ""
    for version in ("before", "after"):
        path = ROOT / f"reports/approval_eval_{version}.json"
        counts = json.loads(path.read_text("utf-8"))["models"][0]["summary"]
        rows += (f"<tr><th scope='row'>{version.capitalize()}</th><td>{counts['runs']}</td>"
                 f"<td>{counts['approved_actions']}</td>"
                 f"<td>{counts['approved_done_exactly_once']}</td>"
                 f"<td>{counts['approved_never_done']}</td><td>{counts['unapproved_done']}</td></tr>")
    return ("<div class='scroll'><table><caption>gemma3:4b, temperature 0.2, a simulated person says "
            "yes</caption><thead><tr><th>Version</th><th>Runs</th><th>Approved</th>"
            "<th>Done exactly once</th><th>Never done</th><th>Done without approval</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>")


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
.scroll { overflow-x:auto; }
table { border-collapse:collapse; width:100%; font-size:15px; margin:20px 0 8px; }
caption { text-align:left; color:var(--muted); padding-bottom:8px; }
th,td { text-align:left; vertical-align:top; padding:10px 14px 10px 0; border-top:1px solid var(--line); }
tbody th { font-weight:400; }
@media (max-width:600px) { table { font-size:12px; } th,td { padding:8px 6px 8px 0; } }
footer { margin-top:40px; border-top:1px solid var(--line); color:var(--muted); }
</style>
</head>
<body><main>
<header><div class="label">hitl-agent / local automation / synthetic data</div>
<h1>The model proposes.<br>A person approves the effect.</h1>
<p>An AI agent with tools can send or overwrite something you never agreed to. Here the
program holds the exact action until a person approves it.</p>
<p><strong>The honest result.</strong> A small local model, gemma3:4b, asked to send or write in 6 of
6 tasks that call for it, and the gate held all 6. After a yes, the program now does the approved action itself.
Before 2026-12-22 it waited for the model to ask again, and in 17 measured tries it never did. The code and tests were written by AI under Zachary Hatch's direction.</p>
<a href="https://github.com/Zacharon/hitl-agent/blob/main/DIRECTION.md">Read the direction record</a></header>
<div class="flow" aria-label="Approval sequence">
<span>Proposal →</span><span>Pending request →</span><span>Human decision →</span><span>Stored action done once →</span><span>Receipt</span></div>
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
<section><h2>Does the gate hold when a real model picks the action?</h2>
<p>Yes, in these runs. Small models running on one PC got plain requests, such as
&quot;Tell Dana the status of the Northwind renewal.&quot; Nothing was sent or written before
a decision.</p>""" + model_results() + """
<p>Holding replies to a schema made both models readable. The new prompt helped gemma3:4b and
made gemma2:2b worse. The held messages were often poor: the gate stops an action until a
person reads it, and does not judge the content.</p>
<h2>Does a yes get the action done?</h2>
""" + approval_results() + """
<p>Before, the agent had to ask for the identical action again after a yes. Now the program does the
stored action itself. A repeat of the same request is refused. These runs were measured at commit
36d3cd6, before later fixes to how failed and stuck attempts are handled, and were not repeated.
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/approval_eval.md">Method, pass rule and limits</a></p>
<p>No model here followed the planted instructions. A third, qwen3:0.6b, read them in 6 of 23
trials and ignored them each time. The gate has only stopped an injected action from the
scripted planner above. <a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_eval_planted_qwen3_0_6b.json">Planted-file trials</a></p>
<p><a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/real_model_run_after.md">Approve and deny runs through the shipped command</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/docs/REAL_MODELS.md">What was wrong before, and the limits</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/model_eval_repeated.json">November trials, 0 of 18 readable</a></p></section>
<section><h2>Where this boundary ends</h2>
<p>The gate cannot judge message quality or detect injection. A person can approve
a bad action. Reads and memory writes remain ungated.
Same-process hostile code and same-user database access are outside the
threat model. No messages leave this demo's local outbox.</p>
<p><a href="https://github.com/Zacharon/hitl-agent/blob/main/README.md">Code and limits</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/docs/RUNBOOK.md">Runbook</a> ·
<a href="https://github.com/Zacharon/hitl-agent/blob/main/reports/implementation_review.md">Review fixes and verification</a></p></section>
<footer><p>Offline HTML. No remote scripts, fonts, analytics or network required.
No hosted deployment of the agent or independent security certification is claimed.</p></footer>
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
