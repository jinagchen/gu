import datetime as dt
import hashlib, importlib.util, json, pathlib, shutil, subprocess, sys, traceback
from types import SimpleNamespace
P=pathlib.Path
batch=P(__file__).parent
prior=P(r'D:\recallflow-maintenance-20261206\main-batch')
source=prior.parent/'source'
trusted=json.loads((prior/'batch.json').read_text())
runner=source/'tools/benchmark/run-competition.py'
diag=source/'tools/benchmark/performance_diagnostics.py'
spec=importlib.util.spec_from_file_location('competition', runner)
rc=importlib.util.module_from_spec(spec); spec.loader.exec_module(rc)
sha=rc.check.digest
now=lambda: dt.datetime.now(dt.timezone.utc).isoformat()
def dump(p,o):
    p.write_text(json.dumps(o,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def git(*args):
    return subprocess.check_output(['git','-C',str(source),*args],text=True).strip()
def emit(message):
    print(now(),message,flush=True)
old=next(s for s in trusted['steps'] if s['name']=='pilot-001')['argv']
arg=lambda flag: old[old.index(flag)+1]
graph=prior/'pilot-001/vamana_disk.index'
old_report=rc.check.load(prior/'pilot-001/build-report.json')
bins=P(arg('--binaries')); dataset=P(arg('--dataset')); registration=P(arg('--registration'))
actual_binaries={name:sha(bins/name) for name in trusted['binaries_sha256']}
assert actual_binaries==trusted['binaries_sha256']
assert sha(graph)==old_report['source_diskann_sha256']
assert sha(dataset/'dataset.json')==trusted['inputs']['pilot']['dataset_sha256']
assert sha(registration)==trusted['inputs']['pilot']['thresholds_sha256']
assert sha(P(arg('--diskann')))==trusted['diskann_sha256']
candidate='1203f21eeb94f73c944bca4d4a8867d346db8e93'
assert not git('diff','--name-only',candidate)
manifest={'created_utc':now(),'candidate':candidate,'source':str(source),'build_base':git('rev-parse','HEAD'),'source_status':git('status','--short'),'candidate_diff':git('diff','--name-only',candidate),'prior_batch':str(prior/'batch.json'),'prior_batch_sha256':sha(prior/'batch.json'),'binaries_sha256':actual_binaries,'runner':str(runner),'runner_sha256':sha(runner),'prior_recorded_runner_sha256':trusted['runner_sha256'],'diagnostics_sha256':sha(diag),'dataset':str(dataset),'dataset_json_sha256':sha(dataset/'dataset.json'),'registration':str(registration),'registration_sha256':sha(registration),'graph':str(graph),'graph_sha256':sha(graph),'prior_build_report_sha256':sha(prior/'pilot-001/build-report.json'),'python':sys.executable,'diskann':arg('--diskann'),'diskann_sha256':sha(P(arg('--diskann'))),'start_free_bytes':shutil.disk_usage(batch).free,'runs':[]}
dump(batch/'short-batch.json',manifest)
for name,percent,prefetch,fixed in [('01-48mib',10,4,True),('02-97mib',20,4,True),('03-73mib',15,4,True),('04-73mib-prefetch0',15,0,True),('05-73mib-settle-flush',15,4,False)]:
    run=batch/name
    args=SimpleNamespace(run=run,run_id=name,dataset=dataset,percent=percent,fixture_mib=None,build_mib=4096,duration_ms=240000,warmup_ms=0,rate=10,read_percent=80,workers=8,seed=20261128,hotspot_seconds=30,sample_ms=100,candidates=64,delta_slots=512,checkpoint_rows=96,fixed_checkpoint=fixed,segment_budget=4,background_mib=8,background_reads=8,backend='windows_iocp',cache='clock',prefetch=prefetch,maintenance='bounded',degree=32,build_l=64,build_threads=6,timeout=2400,formal=False,registration=registration,build_type='Release',binaries=bins,diskann=P(arg('--diskann')))
    result={'run':name,'start_utc':now(),'percent':percent,'prefetch':prefetch,'fixed_checkpoint':fixed,'steps':{},'start_free_bytes':shutil.disk_usage(batch).free}
    manifest['runs'].append(result)
    def stage(label,fn):
        emit(f'{name} {label} start')
        step={'start_utc':now()}; result['steps'][label]=step; dump(batch/'short-batch.json',manifest)
        try:
            value=fn(); step['status']='ok'; return value
        except Exception as exc:
            step['status']='error'; step['error']=str(exc); emit(f'{name} {label} ERROR {exc}'); traceback.print_exc(); raise
        finally:
            step['end_utc']=now(); dump(batch/'short-batch.json',manifest); emit(f'{name} {label} end')
    try:
        limit,count,dimension,expected=stage('setup',lambda:rc.setup(args))
        result['limit_mib']=limit
        job=bins/'job_runner.exe'; exe=bins/'vector_bench.exe'
        stage('convert',lambda:rc.launch(run,job,'convert',args.build_mib,args.timeout,[bins/'vector_build.exe','--config',run/'build.json','--report',run/'build-report.json','--diskann-graph',graph,'--diskann-sha256',manifest['graph_sha256']],watch_disk=True))
        converted=rc.check.load(run/'build-report.json')
        assert converted['source_diskann_sha256']==manifest['graph_sha256'] and converted['published']
        result['initial_build']=converted
        stage('online',lambda:rc.launch(run,job,'online',limit,args.timeout,[exe,'--config',run/'run-config.json','--output',run,'--job-metrics',run/'online-job.json'],watch_disk=True))
        stage('finish',lambda:rc.finish(args,limit,dimension,expected))
        result['status']='pass'
    except Exception as exc:
        result['status']='failed'; result['error']=str(exc)
        # If independent scoring raised before recovery, attempt the unchanged recovery routine only with complete receipts/counters.
        if 'online' in result['steps'] and result['steps']['online']['status']=='ok' and not (run/'recover.log').exists():
            try:
                recovery=stage('recovery_after_finish_error',lambda:rc.recovery(run,args,exe,job,limit,rc.check.load(run/'counters.json'),rc.check.load_rows(run/'writes.jsonl')))
                dump(run/'recovery-after-finish-error.json',recovery)
            except Exception: pass
    try:
        stage('diagnostics',lambda:subprocess.run([sys.executable,str(diag),'--run',str(run),'--output',str(run/'diagnostics.json')],check=True))
    except Exception: pass
    result['end_utc']=now(); result['end_free_bytes']=shutil.disk_usage(batch).free
    result['evidence']={p.name:{'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(run.iterdir()) if p.is_file()}
    dump(batch/'short-batch.json',manifest)
    emit(f'{name} complete {result["status"]}')
manifest['end_utc']=now(); manifest['end_free_bytes']=shutil.disk_usage(batch).free; manifest['graph_sha256_after']=sha(graph)
dump(batch/'short-batch.json',manifest)
emit('BATCH COMPLETE')