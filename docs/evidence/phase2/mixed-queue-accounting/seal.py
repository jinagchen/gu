from freeze import *
def finish(n):
 m=n/'meta';e=Path(E)
 assert read(m/'before.json')==read(m/'after.json')
 assert not (n/'manifest.json').exists()
 for f,(size,h) in check(m/'inputs.json').items():assert sha(f)==h
 for p in (n/'scripts').glob('*.py'):assert sha(p)==sha(e/p.name)
 for p in e.glob('*.csv'):assert sha(p)==sha(n/('audit' if p.stem=='negative' else 'tables')/p.name)
 save(m/'delivery.json',{p.name:sha(p) for p in e.iterdir()})
 save(n/'audit/final.json',dict(at=now(),scope_equal=True,unreadable=read(m/'after.json')['blocked'],free=shutil.disk_usage(n).free,commands=['scope.py N before (first failed; recorded separately)','record.py N scope before','record.py N freeze','record.py N select_stage','record.py N analyze','record.py N verify','record.py N paths','record.py N verify','record.py N negative','record.py N offline N/recomputed','record.py N scope after','seal.py N'],checks={p.parent.name:read(p) for p in (n/'audit').glob('*/exit.json')},limitations='README.md; no recovery or workload replay. Scope excludes .git, delivered E, contents of inaccessible ignored directories and unused historical files.'))
 assert all(read(p)['code']==0 for p in (n/'audit').glob('*/exit.json'))
 assert shutil.disk_usage(n).free>40*2**30
 snap={f.relative_to(n).as_posix():[f.stat().st_size,sha(f)] for f in n.rglob('*') if f.is_file()}
 seal(n/'manifest.json',snap)
 print('SEALED',len(snap),sum(x[0] for x in snap.values()),sha(n/'manifest.json'))
if __name__=='__main__':finish(Path(sys.argv[1]).resolve())
