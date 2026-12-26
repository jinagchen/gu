"""Reproduce only in a new batch. Historical batch: use audit.py instead."""
from common import *
from build import build
from register import register
import run
from check_queue import check

def main():
 action=sys.argv[1];b=P(sys.argv[2]).resolve();assert b.parent==P('D:/') and re.fullmatch('rf-pair-[0-9]{8}-[0-9]{6}',b.name)
 os.environ['MSBUILDDISABLENODEREUSE']='1';run.check=check
 if action=='build':
  protocol=P(sys.argv[3]);assert protocol.is_file();space(b.parent,6);b.mkdir()
  for key in ['meta','runs','scripts','tables']:(b/key).mkdir()
  for f in P(__file__).parent.iterdir():
   if f.suffix in ['.py','.ps1','.hpp']:shutil.copyfile(f,b/'scripts'/f.name)
  shutil.copyfile(protocol,b/'meta/protocol.md');prep(b);build(b,'formal');return
 assert P(__file__).parent.resolve()==b/'scripts'
 if action in ('single','formal'):
  register(b,'formal',action=='single');run.execute(b,'formal')
 elif action=='diag':
  from instrument import instrument
  instrument(b);build(b,'diag');register(b,'diag');run.execute(b,'diag')
 else:raise ValueError(action)
if __name__=='__main__':main()
