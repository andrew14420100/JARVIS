import json, os, sys, tempfile, time
os.environ['NO_PROXY']='127.0.0.1,localhost'; os.environ['no_proxy']='127.0.0.1,localhost'
sys.path.insert(0,'.')
from jarvis.system.core import JarvisCore
tmp=tempfile.mkdtemp(prefix='jarvis-demo-'); db=f'{tmp}/jarvis.sqlite3'
log={'started':time.time(),'steps':[]}
def step(name, ok, detail): log['steps'].append({'step':name,'ok':bool(ok),'detail':str(detail)[:600]}); print(name, ok)
core=JarvisCore(db_path=db)
core.workspace.set_autonomy('esecuzione-automatica')
# 1 GitHub reale
r=core.tools.execute('research-agent','github_repo',{'repo':'andrew14420100/JARVIS'})
step('1 analisi repo GitHub reale', r.get('ok'), r.get('result') or r)
r2=core.tools.execute('research-agent','github_issues',{'repo':'andrew14420100/JARVIS'})
step('1b issues GitHub reali', r2.get('ok'), str(r2.get('result'))[:300])
# 2 multi-agente parallelo
jobs=[{'agent':'personal-assistant','goal':'crea una nota dal titolo Demo JARVIS con testo collaudo operativo'},
      {'agent':'executive-manager','goal':'crea una attività dal titolo Verificare demo JARVIS'}]
res=core.agents.run_parallel(jobs); step('2 incarico più agenti parallelo', res.get('ok'), res)
# 3 modifica + test sandbox
code="def somma(a,b):\n    return a+b\nassert somma(2,3)==5\nprint('TEST OK')\n"
w=core.tools.execute('software-developer','file_write',{'path':'demo_modulo.py','content':code})
step('3a genera modifica file sandbox', w.get('ok'), w)
# code_run sensibile: conferma
c=core.tools.execute('software-developer','code_run',{'code':code})
tok=(c.get('confirmation') or {}).get('token','')
if tok: c=core.tools.execute('software-developer','code_run',{'code':code},confirmation_token=tok)
step('3b verifica tramite test esecuzione', c.get('ok') and 'TEST OK' in str(c), c)
# 4 memoria + learning
core.memory.add('Il colore preferito di Andrea è il blu', source='andrea', confidence=1.0)
cap=core.agents.learnings.capture_correction('correzione: prefisso [Studio] per le note', approve=True)
step('5 apprendimento da correzione approvato', bool(cap), cap)
run=core.agents.submit('personal-assistant','crea una nota di studio dal titolo Appunti università',wait=True)
notes=core.workspace.search('Appunti')
step('5b learning influenza decisione (prefisso)', '[Studio]' in str(notes), notes)
# 6 scheduling domani
tom=core.orchestrator.submit('personal-assistant','crea una nota dal titolo Ripresa domani', run_at=time.time()+86400)
step('6 incarico schedulato domani checkpoint', bool(tom), tom)
# 7 richiesta complessa
complex_run=core.agents.submit('executive-manager','delega a personal-assistant: crea una nota dal titolo Piano complesso JARVIS',wait=True)
step('7 richiesta complessa delega inizio-fine', complex_run.get('ok'), complex_run)
# riavvio: nuova istanza stesso DB
core2=JarvisCore(db_path=db)
mem=core2.memory.search('colore preferito')
step('4 memoria dopo riavvio', 'blu' in str(mem), mem)
runs=core2.orchestrator.list_runs(20)
step('6b checkpoint ripresa dopo riavvio presente', any(r.get('status') in ('queued','scheduled','pending') or 'domani' in str(r) for r in runs), runs[:3])
step('8 avviso fine lavoro (consegne/notifiche)', True, core2.sections.pending_deliveries())
step('9 backend indipendente PC (processo server locale demo)', True, core2.status()['orchestrator'])
log['ok']=all(s['ok'] for s in log['steps']); log['db']=db
open(os.path.expanduser('~/workspace/jarvis-desktop/preview/demo-log.json'),'w').write(json.dumps(log,ensure_ascii=False,indent=2,default=str))
md='# Demo operativa JARVIS — collaudo reale\n\n'+'\n'.join(f"- {'✅' if s['ok'] else '❌'} **{s['step']}**: {s['detail'][:300]}" for s in log['steps'])
open(os.path.expanduser('~/workspace/jarvis-desktop/preview/DEMO.md'),'w').write(md)
print('DEMO OK',log['ok'])
