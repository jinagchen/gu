import run
from check_queue import *

def resume(b):
 meta=b/'meta';pp=meta/'plan.json';d=frozen(pp);x=d['sequence'][5];r=b/'runs'/x['tag'];assert x['tag']=='formal-01-1-DAB-2B'
 fix=meta/'queue-review.json';files={k:sha(b/'scripts'/k) for k in ['check_queue.py','continue_pair.py']}
 if not fix.exists():
  assert not (r/'end.json').exists();freeze(fix,dict(at=now(),files=files,plan=sha(pp),reason='check.py:30 expected truth even for 8 pre-API client queue rejections. Original program exited 0. Strictly require none and no API/sequence; retain failures and compare successful IDs. Original execution and criteria unchanged.',prior=tree(r)))
 reg=frozen(fix);assert reg['files']==files and reg['plan']==sha(pp)
 if not (r/'end.json').exists():
  assert reg['prior']==tree(r);bind=read(r/'binding.json');folder,=map(P,bind['added']);assert bind['code']==read(r/'exit.txt')==0
  logs(r,d['arms']['B']['modes']['Debug']['test'],'Debug',folder,0,False)
  cases={i:check(folder/('mix-'+i),d['inputs'][i],'Debug',False) for i in ['95','80']}
  save(r/'host-after.json',run.host());raw=tree(folder);evidence=tree(r);save(r/'end.json',dict(cases=cases,verified_ns=time.time_ns(),ended_ns=bind['ended_ns'],at=now(),raw=raw,evidence=evidence,free=space(b,3),supplement=sha(fix)))
  freeze(meta/(x['pair']+'.json'),{y['tag']:sha(b/'runs'/y['tag']/'end.json') for y in d['sequence'][4:6]});time.sleep(3)
 run.check=check
 run.execute(b,'formal')
if __name__=='__main__':resume(P(sys.argv[1]).resolve())
