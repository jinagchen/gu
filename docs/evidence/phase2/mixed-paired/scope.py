"""Read-only comparison: report all drift, including changes outside this experiment."""
from common import *
b=P(sys.argv[1]).resolve()
start=frozen(b/'meta/before.json')
assert P.cwd()==P(start['repo']) and sha(b/'meta/before.json')==frozen(b/'meta/plan.json')['before']
prior=start['files']
current=checkout()
missing=sorted(prior.keys()-current.keys())
added=sorted(current.keys()-prior.keys())
changed=sorted(n for n in prior.keys()&current.keys() if prior[n]!=current[n])
print(now(), 'branch/head',git('branch','--show-current'),git('rev-parse','HEAD'))
print('staged delta from baseline:',git('diff','--cached','--name-status',start['head']))
print('original',len(prior),'identical',len(prior)-len(missing)-len(changed),'missing',missing,'added',added,'changed',changed,flush=True)
for n in missing:
 data=sp.check_output(['git','show',start['head']+':'+n])
 print('baseline blob matches:',n,hashlib.sha256(data).hexdigest()==prior[n])
origin()
actual=tree(h)
assert actual==start['history']
print(now(),'history identical',len(actual),flush=True)
assert not changed and all(n.startswith('docs/evidence/phase2/final/') and n.endswith('.png') for n in missing)
print('strict scope equal:',not (missing or changed or added) and git('diff','--cached','--name-status')==start['staged'] and start['head']==git('rev-parse','HEAD') and start['branch']==git('branch','--show-current'))
