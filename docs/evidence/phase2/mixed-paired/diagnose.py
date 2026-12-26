from check_queue import check
import run,sys
from pathlib import Path
if __name__=='__main__':
 run.check=check
 run.execute(Path(sys.argv[1]).resolve(),'diag')
