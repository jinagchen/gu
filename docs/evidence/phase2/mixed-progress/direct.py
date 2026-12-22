from run import *
b=P(__file__).parent;v=sys.argv[1];d=b/v
for m in (['Debug'] if v=='reg-old' else ['Debug','Release']):
 r=d/'runs'/('direct-'+m);r.mkdir();x=d/f'build/{m}/dynamic_engine_test.exe';os.environ.update(TEMP=str(d/'temp'),TMP=str(d/'temp'));argv=[str(x),'--maintenance-view'];assert shutil.disk_usage(d).free>41<<30
 freeze(r/'registration.json',dict(argv=argv,at=now(),exe=sha(x),source=sha(d/('meta/source.json' if v=='reg-old' else 'meta/Debug-orig-source.json')),expect='original loses checkpoint turn, fixed no lost turn, confirmed after reopen'))
 with (r/'console.log').open('xb') as f:c=sp.run(argv,stdout=f,stderr=sp.STDOUT,timeout=30).returncode
 (r/'exit.txt').write_text(str(c));log=(r/'console.log').read_text();print(m,log,c);assert (c==1 and 'must not lose' in log and '1 failures' in log) if v=='reg-old' else (not c and '0 failures' in log)
