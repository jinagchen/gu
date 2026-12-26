from attribute import *
import copy,argparse

def negative(b):
 d=frozen(b/'meta/plan.json');r=b/'runs'/d['sequence'][4]['tag'];p=P(read(r/'binding.json')['added'][0])/'mix-80';w=rows(p,'writes');a=rows(p,'receipts')
 def reject(name,fn):
  try:fn()
  except AssertionError:print('detected',name);return
  raise RuntimeError(name+' undetected')
 for name in ['missing','swap_arm','disorder','diag_in_formal']:
  alt=copy.deepcopy(d);s=alt['sequence']
  if name=='missing':s.pop(6)
  if name=='swap_arm':s[4]['arm']='B'
  if name=='disorder':s[4:8]=s[6:8]+s[4:6]
  if name=='diag_in_formal':s[4]['group']='diag';s[4]['argv'].extend(['--observe','detail'])
  reject(name,lambda:check_schedule(alt))
 reject('lost_receipt',lambda:receipts(w,a[1:]))
 bad=copy.deepcopy(d['inputs']['80']);bad['trace.jsonl']='0'*64;reject('trace_drift',lambda:verify_inputs(p,bad))

def integrity(b):
 start=frozen(b/'meta/before.json');assert P.cwd()==P(start['repo']);assert start['head']==git('rev-parse','HEAD') and start['branch']==git('branch','--show-current') and start['staged']==git('diff','--cached','--name-status')
 assert checkout()==start['files'];print('checkout',len(start['files']),flush=True)
 assert tree(h)==start['history'];print('historical files',len(start['history']),flush=True)
 assert sha(b/'meta/before.json')==frozen(b/'meta/plan.json')['before'];origin()

def rebuild(b):
 runs=[];ops={};seen=set()
 for stage in ['formal','diag']:
  z,data=table(b,stage);runs.extend(z);ops.update(data)
  if stage=='formal':
   dec=frozen(b/'meta/decomposition.json');assert tree(b/'tables/formal')==dec['tables'] and sha(b/'scripts/decompose.py')==dec['script']
   for name,rows0 in rawtables(z,data).items():assert render(rows0)==(b/'tables/formal'/(name+'.csv')).read_text(encoding='utf8')
  else:assert min(x['start'] for x in z)>dec['at']
 for x in runs:
  if x['status']!='not_run':assert x['instance'] not in seen;seen.add(x['instance'])
 assert {p.name for p in (b/'runs').iterdir()}=={x['tag'] for x in runs}
 tables=rawtables(runs,ops);large=attributed(tables);print('verified',len(seen),'instances',sum(x['q'] for x in runs if x['status']!='not_run'),'Top10',flush=True)
 return tables,large

def main():
 parser=argparse.ArgumentParser();parser.add_argument('batch',type=P);parser.add_argument('--export',type=P);parser.add_argument('--scope',action='store_true');args=parser.parse_args();b=args.batch.resolve();negative(b)
 if args.scope:integrity(b)
 tables,large=rebuild(b)
 for dest,tab in [(args.export or P(__file__).parent,tables),((args.export/'large') if args.export else b/'tables/final/large',large)]:
  if args.export:dest.mkdir()
  for name,z in tab.items():
   file=dest/(name+'.csv');text=render(z)
   if args.export:
    with file.open('x',encoding='utf8',newline='') as f:f.write(text)
   else:assert file.read_text(encoding='utf8')==text,file
 print('tables',list(tables),list(large),'OK')
if __name__=='__main__':main()
