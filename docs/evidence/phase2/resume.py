"""One supplemental AC-only detail pair after the isolated DA. Never replaces DA."""
from pathlib import Path
import ctypes, os, shutil, sys, msvcrt

original = Path('D:/rf-p0-1219-172247')
sys.path.insert(0,str(original/'source/tools/benchmark'))
from phase2 import (command, check_freeze, digest, dump, environment, inventory, now,
                    read, require, run_one, STABLE, SENSITIVITY)


def ac():
    buf = (ctypes.c_ubyte * 12)()
    require(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(buf)) and buf[0]==1,
            'AC power required; no experiment started')


def start(b):
    ac()
    require(b.parent==Path('D:/') and b.name.startswith('rf-p0-') and b.name.isascii(), 'D:/rf-p0-ASCII')
    require((original/'STOP').is_file() and read(original/'isolation01/verified.json')['unchanged'], 'isolation')
    require(digest(original/'registration.json')=='447b171a745e43dfffc41050289a15df47101971a00076fe06697b249ff01a20','wrong parent')
    require(shutil.disk_usage(original).free>=75*2**30,'need 75 GiB')
    parent=check_freeze(original)
    b.mkdir()
    for name in ('meta','evidence','runs','temp'):
        (b/name).mkdir()
    os.environ['TEMP']=os.environ['TMP']=str(b/'temp')
    # Immutable parent source, dependency inventory and original seed remain read-only.
    files=read(original/'meta/frozen.json')
    for name in ('build/Release','preflight'):
        shutil.copytree(original/name,b/name)
        for k,v in inventory(b/name).items():
            require(files[str(original/name/k)]==v,'copy changed')
            files[str(b/name/k)]=v
    dump(b/'meta/frozen.json',files)
    a=environment(b)
    names=['da','db']
    commands={n:command(a,n) for n in names+STABLE+SENSITIVITY}
    reg=dict(parent,order=names,commands=commands,registered_at=now(),parent=str(original),
             frozen=digest(b/'meta/frozen.json'),parent_candidate=parent['frozen'],
             controller=digest(Path(__file__)),note='Supplement only: parent DA incomplete. No pooled results. AC required.')
    dump(b/'registration.json',reg)
    dump(b/'registration.sha256.json',dict(sha256=digest(b/'registration.json')))
    for name in names:
        ac()
        require(not (b/'STOP').exists(),'paused')
        result=run_one(a,name)
        ac()
        require(result['integrity'],'isolate this batch')
        if result['queue_only']:
            dump(b/'meta'/(name+'-queue.json'),dict(at=now(),facts=result,
                 reason='Frozen audit passed limits, receipts, terminals, recovery and versions. Client queue only. Failure retained.'))
    print('Diagnostic pair complete. Check power event history before attribution.')


if __name__=='__main__':
    if sys.argv[1:] == ['--check-power']:
        ac()
        print('AC online')
    else:
        ac()
        with (original/'meta/serial.lock').open('a+b') as lock:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            start(Path(sys.argv[1]).resolve())
