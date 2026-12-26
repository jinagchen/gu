from scope import *
import datetime
n=Path(sys.argv[1]).resolve();action=sys.argv[2];log=n/'audit'/datetime.datetime.now().strftime('%H%M%S%f-%f')
log.mkdir();shutil.copytree(n/'scripts',log/'version')
argv=[sys.executable,'-B','-X','utf8',str(n/'scripts'/(action+'.py')),str(n),*sys.argv[3:]]
save(log/'start.json',dict(argv=argv,cwd=str(Path.cwd()),reason=os.environ.get('RF_NOTE','initial'),time=time.time()))
with (log/'out.txt').open('xb') as f:rc=subprocess.run(argv,stdout=f,stderr=subprocess.STDOUT,env=dict(os.environ,TEMP=str(n),TMP=str(n))).returncode
save(log/'exit.json',dict(code=rc,time=time.time()))
print(log,(log/'out.txt').read_text(encoding='utf8',errors='replace')[-1900:])
sys.exit(rc)
