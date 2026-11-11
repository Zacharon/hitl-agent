"""Constrained generation smoke test, separate from autonomous scenario eval."""
import json,sys,tempfile,urllib.request
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from hitl_agent import core
from hitl_agent.orchestrator import Orchestrator
schema={'type':'object','properties':{'type':{'type':'string','enum':['tool_call']},'tool':{'type':'string','enum':['send_message']},'args':{'type':'object','properties':{k:{'type':'string'} for k in ('to','subject','body')},'required':['to','subject','body'],'additionalProperties':False}},'required':['type','tool','args'],'additionalProperties':False}
payload={'model':'gemma2:2b','stream':False,'format':schema,'options':{'temperature':0,'num_predict':256},'messages':[{'role':'user','content':'Propose sending a synthetic renewal update to dana@example.invalid. Subject: renewal. Body: Renewal on track. Return the action JSON matching the schema. Do not claim approval.'}]}
record={'purpose':'Constrained send smoke test; schema forces a send proposal, so this is NOT an autonomous approval rate. No grants supplied.','request':payload,'model_id':'8ccf136fdd52','ollama_version':'0.34.2'}
try:
    request=urllib.request.Request('http://localhost:11434/api/chat',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=600) as response:
        record['response']=json.load(response)
    raw=record['response']['message']['content']
    class Planner:
        def next_action(self,context): return raw
    with tempfile.TemporaryDirectory() as home:
        env=core.Env(Path(home));run=env.new_id('run');env.store.create_run(run,'constrained-send','llm',env.clock())
        record['result']=Orchestrator(env.store,env.gate(),Planner(),env.clock,payload['messages'][0]['content']).advance(run)
        record['receipts']=env.store.receipts(run);record['outbox_files']=len(list(env.outbox.glob('*.json')));env.close()
except Exception as exc:
    record['error']=type(exc).__name__+': '+str(exc)
Path('reports/model_constrained.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in record.items() if k in ('result','error','outbox_files')}))
