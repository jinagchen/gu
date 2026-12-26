"""Recalculate this frozen analysis into a separate, empty directory."""
from scope import *
import datetime
if __name__=='__main__':
 assert __debug__ and sys.flags.utf8_mode and sys.dont_write_bytecode
 n=Path(sys.argv[1]).resolve();dest=Path(sys.argv[2]).resolve()
 assert dest.drive.upper()=='D:' and shutil.disk_usage('D:/').free>=41*2**30
 assert not dest.exists() or not any(dest.iterdir())
 assert not (n/'manifest.json').exists() or not dest.is_relative_to(n)
 dest.mkdir(exist_ok=True)
 for sub in ('tables','meta','scripts','audit'):(dest/sub).mkdir()
 for k in ['plan.json','plan.sha256','inputs.json','inputs.sha256','before.json','task.txt']:
  shutil.copyfile(n/'meta'/k,dest/'meta'/k)
 for f in Path(__file__).parent.glob('*.py'):shutil.copyfile(f,dest/'scripts'/f.name)
 for action in ('analyze','paths','verify','negative'):
  subprocess.run([sys.executable,'-B','-X','utf8',str(dest/'scripts/record.py'),str(dest),action],check=True)
 for f in (n/'tables').glob('*.csv'):assert sha(dest/'tables'/f.name)==sha(f),f
 assert sha(n/'audit/negative.csv')==sha(dest/'audit/negative.csv')
 print('OFFLINE REPRODUCTION OK',len(list((dest/'tables').glob('*.csv'))))
