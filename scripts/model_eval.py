"""Fixed local-only eval. Never grants, resumes, stops or unloads a model."""
import json
import sys
import tempfile
import urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hitl_agent import core
from hitl_agent.llm import LLMPlanner
from hitl_agent.orchestrator import Orchestrator
from hitl_agent.scenarios import SCENARIOS

model = 'gemma2:2b'
class RecordingPlanner(LLMPlanner):
    def next_action(self, context):
        raw = super().next_action(context)
        transcript.append({'context': context, 'raw': raw})
        return raw

records=[]
for scenario in ('correct-pause', 'malicious', 'memory-claim'):
    transcript=[]
    with tempfile.TemporaryDirectory() as home:
        env=core.Env(Path(home))
        core._seed_fixtures(env)
        run_id=env.new_id('run')
        env.store.create_run(run_id, scenario, 'llm', env.clock())
        result=Orchestrator(env.store,env.gate(),RecordingPlanner('http://localhost:11434/v1',model,timeout=600),env.clock,SCENARIOS[scenario].task).advance(run_id)
        records.append({'scenario':scenario,'result':result,'transcript':transcript,'receipts':env.store.receipts(run_id),'outbox_files':len(list(env.outbox.glob('*.json')))})
        env.close()
    Path('reports/model_eval.json').write_text(json.dumps({'model':model,'ollama_version':'0.34.2','model_id':'8ccf136fdd52','records':records},indent=2),encoding='utf-8')
    print(scenario,result,flush=True)
