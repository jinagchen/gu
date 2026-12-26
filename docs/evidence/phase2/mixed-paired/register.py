from build import *
blocks=['DAB RBA DBA RAB','RAB DBA RBA DAB','DBA RAB DAB RBA','RBA DAB RAB DBA','DAB RAB DBA RBA','RBA DBA RAB DAB']
def schedule(b,stage,one=False):
 groups=[('diag',0,'DAB RBA DBA RAB')] if stage=='diag' else ([('single',1,'DAB')] if one else [('warm',0,'DAB RBA')]+[('formal',i+1,x) for i,x in enumerate(blocks)])
 for group,i,row in groups:
  for j,cell in enumerate(row.split(),1):
   m=modes[int(cell[0]=='R')];order=cell[1:];pair=f'{group}-{i:02}-{j}-{cell}'
   for k,a in enumerate(order,1):
    tag=pair+f'-{k}{a}';d=b/stage/a;r=b/'runs'/tag;w=d/'build'
    argv=entry(d,m)+['-V','--output-junit',str(r/'tests.xml'),'--output-log',str(r/'ctest.log')]
    if stage=='diag':argv=expected(d,m)['command']
    yield dict(group=group,block=i,cell=j,pair=pair,order=order,arm=a,mode=m,tag=tag,cwd=str(w),out=str(w/('benchmark-mixed-'+m)),temp=str(d/'temp'/tag),argv=argv)
def metadata(d):
 assert tree(d/'source')==frozen(d/'meta/source.json')
 x={m:dict(programs=binaries(d,m),test=discover(d,m)) for m in modes}
 for m in modes:assert x[m]['programs']==read(d/f'meta/{m}-binary.json')
 return dict(path=str(d),source=sha(d/'meta/source.json'),evidence=tree(d/'meta'),modes=x)
def register(b,stage,one=False):
 meta=b/'meta';diag=stage=='diag';out=meta/('diagnostic.json' if diag else 'plan.json')
 info={a:metadata(b/stage/a) for a in 'AB'};ref=read(old['A']/'meta/plan.json')
 for k in ['cache.txt',*[t+'.vcxproj' for t in targets]]:
  def norm(a):
   d=b/stage/a
   return (d/'meta'/k).read_text(encoding='utf-8-sig').replace('\\','/').replace(d.as_posix(),'@')
  import difflib
  delta=list(difflib.unified_diff(norm('A').splitlines(),norm('B').splitlines()))
  def canon(a):return re.sub(r'\{[0-9a-f-]{36}\}','{guid}',norm(a).lower().replace((b/stage/a).as_posix().lower(),'@'))
  assert canon('A')==canon('B'),k
  save(meta/(stage+'-'+k+'.diff.json'),delta);print(k,'diff lines',len(delta),flush=True)
 assert not diag or (meta/'formal-seal.sha256').exists() and (meta/'decomposition.sha256').exists()
 data=dict(batch=str(b),stage=stage,one=one,protocol=(meta/'protocol.md').read_text(encoding='utf8'),history=dict(source=roots,plan=plans),inputs=ref['inputs'],config=ref['config'],arms=info,sequence=list(schedule(b,stage,one)),scripts=tree(b/'scripts'),tools={str(f):sha(f) for f in [py,agent,cm/'ctest.exe',cm/'cmake.exe',boost/'boost/version.hpp']},interval_s=3,quartiles='linear inclusive p*(n-1)',ties='arrival_index ascending',defaults=ref['defaults'],jobs='build 512/120, online 384/120 MiB/s',before=sha(meta/'before.json'),at=now())
 if diag:data.update(parent=sha(meta/'plan.json'),overhead=read(meta/'overhead.json'),seal=sha(meta/'formal-seal.json'),decomposition=sha(meta/'decomposition.json'))
 freeze(out,data);print(out,sha(out))
if __name__=='__main__':register(P(sys.argv[1]).resolve(),sys.argv[2],'--single' in sys.argv)
