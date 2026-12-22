from run import *
def inventory(a):return {p.relative_to(a).as_posix():sha(p) for p in a.rglob('*') if p.is_file()}
def ledger(a):
 ack=sorted(rows(a,'receipts'),key=lambda x:int(x['sequence']));assert [int(x['sequence']) for x in ack]==list(range(1,105));latest={int(x['id']):(int(x['sequence']),int(x['payload']['row'])) for x in ack};assert len(latest)==54
 return ['104 999997 54']+[f'{i} {s} {row}' for i,(s,row) in sorted(latest.items())]
def test(d,m):
 r=d/'runs'/('recovery-'+m);r.mkdir();env=dict(os.environ,TEMP=str(d/'temp'),TMP=str(d/'temp'),PYTHONUTF8='1',OPENBLAS_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1')
 plan=read(d/'meta/plan.json');assert exe(d,m)==plan['programs'][m] and shutil.disk_usage(d).free>41<<30
 c=list(plan['tests'][m]['command']);c[c.index('--output-parent')+1]=r.as_posix();c+=['--query-fraction','80'];helper=d/f'recovery-build/{m}/check_latest.exe';clone=r/'copy';clone.mkdir();verify=[c[c.index('--job-runner')+1],'384','120',str(r/'job.json'),str(helper)]
 freeze(r/'registration.json',dict(at=now(),case=c,verify=verify,exe=sha(helper),cwd=str(clone),plan=sha(d/'meta/plan.json'),expect='all writes and 54 latest values; new Insert 999997@105 then reopen; source hashes unchanged'))
 with (r/'console.log').open('xb') as out:code=sp.run(c,stdout=out,stderr=sp.STDOUT,env=env,timeout=120).returncode
 (r/'exit.txt').write_text(str(code));a,=r.glob('mixed-*/mix-80');assert not code and check(a,plan['inputs']['80'])[1]==104
 before=inventory(a);save(r/'before.json',before);shutil.copytree(a,clone,dirs_exist_ok=True);assert inventory(clone)==before and all(not os.path.samefile(a/p,clone/p) for p in before)
 (clone/'latest.txt').write_text('\n'.join(ledger(a))+'\n');print(m,verify,flush=True)
 with (r/'reopen.log').open('xb') as out:rc=sp.run(verify,cwd=clone,env=env,stdout=out,stderr=sp.STDOUT,timeout=130).returncode
 (r/'reopen.exit').write_text(str(rc));after=inventory(a);save(r/'after.json',after);print(rc,(r/'reopen.log').read_text()[-140:]);assert before==after and not rc and read(r/'job.json')['exit_code']==0
if __name__=='__main__':
 for m in ['Debug','Release']:test(P(sys.argv[1]).resolve(),m)
