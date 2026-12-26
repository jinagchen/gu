from pathlib import Path
import hashlib,sys,subprocess,json,os,time,shutil
E='docs/evidence/phase2/mixed-queue-accounting'
def sha(p):
 with open(p,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def git(*a):return subprocess.check_output(['git','--no-optional-locks',*a]).decode('utf8').strip('\n\0')
def scope():
 root=Path.cwd()
 import concurrent.futures
 files={};blocked={};todo=[]
 def onerr(x):
  p=Path(x.filename);k=p.relative_to(root).as_posix()
  assert git('check-ignore',k) and k.startswith(('build/','runs/','.venv/'))
  blocked[k]=[x.errno,p.stat().st_mtime_ns]
 for path,dirs,names in os.walk(root,onerror=onerr):
  d=Path(path)
  dirs[:]=[k for k in dirs if k!='.git' and (d/k).relative_to(root).as_posix()!=E]
  for f in names:
   todo.append(d/f)
 def inspect(p):
  try:files[p.relative_to(root).as_posix()]=[p.stat().st_size,sha(p)]
  except PermissionError as x:onerr(x)
 with concurrent.futures.ThreadPoolExecutor(10) as pool:list(pool.map(inspect,todo))
 print('unreadable',len(blocked))
 status=git('status','--porcelain=v1','-uall','-z').split('\0')
 return dict(blocked=blocked,branch=git('branch','--show-current'),head=git('rev-parse','HEAD'),staged=git('diff','--cached','--raw','--no-abbrev'),index=hashlib.sha256(git('ls-files','-s','-z').encode()).hexdigest(),status=[x for x in status if not x[3:].startswith(E+'/')],files=files)
def save(p,x):
 with p.open('x',encoding='utf8') as f:json.dump(x,f,ensure_ascii=False,sort_keys=True,indent=1)
if __name__=='__main__':
 b=Path(sys.argv[1]); assert __debug__ and shutil.disk_usage(b).free>41*2**30
 a=scope();save(b/'meta'/(sys.argv[2]+'.json'),a)
 print(len(a['files']),a['head'],sum(x[0] for x in a['files'].values()))
 if sys.argv[2]!='before':
  z=json.loads((b/'meta/before.json').read_bytes())
  print([k for k in z if z[k]!=a[k]], [k for k in z['files'].keys()|a['files'].keys() if z['files'].get(k)!=a['files'].get(k)][:40])
  assert z==a
