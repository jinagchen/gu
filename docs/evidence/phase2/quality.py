"""Offline retrieval quality, independent of throughput and acceptance scores."""
from pathlib import Path
import csv
import json
import shutil
import subprocess
import sys
import os
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'tools/benchmark'))
from initial_graph import digest, require, read
from phase1_audit import dump


def truth(run, checkpoint, out):
    # SIFT1M components are integral float32. Double precision dot products
    # and norms are exact here; keep the ID as a deterministic tie breaker.
    vectors = np.fromfile(run/'inputs/base.f32', '<f4').reshape(-1,128)
    ids = np.fromfile(run/'inputs/base.ids.u64', '<u8')
    updates = np.fromfile(run/'inputs/updates.f32', '<f4').reshape(-1,128)
    queries = np.fromfile(run/'inputs/queries.f32', '<f4').reshape(-1,128)[:512]
    require(np.array_equal(ids,np.arange(1,1000001)), 'base IDs')
    versions = {}
    records = sorted((json.loads(line) for line in (run/'receipts.jsonl').read_bytes().splitlines()),
                     key=lambda r:int(r['sequence']))
    extra = {}
    for i,w in enumerate(records[:checkpoint],1):
        require(i == int(w['sequence']), 'non-contiguous writes')
        key = int(w['id'])
        values = updates[int(w['payload']['row'])]
        if key <= len(ids):
            vectors[key-1] = values
        else:
            extra[key] = values
        versions[key] = i
    require(len(records)>=checkpoint, 'missing writes')
    if extra:
        ids = np.concatenate([ids,np.array(list(extra),dtype='<u8')])
        vectors = np.vstack([vectors,*extra.values()])
    require(all(np.all((x>=0)&(x<=255)&(x==np.floor(x))) for x in (vectors,queries)), 'non-byte SIFT')
    data = vectors.astype(np.float64)
    norms = np.einsum('ij,ij->i',data,data)
    expected = []
    for offset in range(0,len(queries),16):
        block = queries[offset:offset+16].astype(np.float64)
        distances = block @ data.T
        distances *= -2
        distances += norms
        distances += np.einsum('ij,ij->i',block,block)[:,None]
        for d in distances:
            eligible = np.flatnonzero(d <= np.partition(d,9)[9])
            top = eligible[np.lexsort((ids[eligible],d[eligible]))[:10]]
            expected.append(list(map(int,ids[top])))
    dump(out/'truth.json',expected)
    return expected,versions


def run_probe(b, name, out):
    run = b/'runs'/name
    require(read(b/'evidence'/name/'review.json')['integrity'], 'unverified case')
    hashes = read(b/'evidence'/name/'hashes.json')
    out.mkdir(parents=True)
    for f in ['quality.cpp','quality.cmd','quality.py']:
        shutil.copyfile(HERE/f,out/f)
    with (out/'build.log').open('xb') as log:
        subprocess.run(['cmd','/d','/c','quality.cmd',str(b),'D:/rf-rc-20261210/offline-package/vendor/boost'],
                       cwd=out,stdout=log,stderr=subprocess.STDOUT,check=True)
    current = read(run/'index/CURRENT')
    manifest = read(run/'index'/current['manifest'])
    checkpoint = int(manifest['checkpoint_sequence'])
    require(digest(run/'index'/current['manifest'])==current['sha256'], 'manifest digest')
    require(checkpoint<=read(b/'evidence'/name/'review.json')['acks'], 'unreceipted diagnostic write')
    require(checkpoint>0 and manifest['wal_replay_after']==str(checkpoint),'invalid checkpoint')
    files = ['index/CURRENT','index/'+current['manifest'],'run-config.json','trace.jsonl']
    files += ['inputs/'+k for k in ('base.ids.u64','base.f32','queries.f32','query.ids.u64','updates.f32')]
    for segment in manifest['segments']:
        files += ['index/segments/'+segment['uuid']+'/'+k for k in ('segment.json','graph.bin','versions.bin')]
    require(all(digest(run/k)==hashes[k] for k in files+['receipts.jsonl']), 'source changed')
    dump(out/'registration.json',dict(source=name,checkpoint=checkpoint,manifest=manifest,
        hashes={k:hashes[k] for k in files+['receipts.jsonl']},queries='first 512 rows',limit=73,
        policy='no WAL tail or automatic maintenance, query budget, cold on for B',
        tools={f.name:digest(f) for f in out.glob('quality.*')}))
    exact,versions = truth(run,checkpoint,out)
    result = {}
    for mode in ('off','on'):
        clone = out/mode
        require(shutil.disk_usage(out).free>12*2**30,'disk')
        for k in files:
            dest = clone/k
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(run/k,dest)
            require(not dest.samefile(run/k) and digest(dest)==hashes[k], 'clone mismatch')
        with (clone/'answers.csv').open('xb') as log, (clone/'stderr.txt').open('xb') as err:
            command = [b/'build/Release/job_runner.exe',73,2400,clone/'job.json',out/'quality.exe',mode,checkpoint]
            subprocess.run(list(map(str,command)),cwd=clone,stdout=log,stderr=err,check=True)
        job = read(clone/'job.json')
        require(job['limit_commit_bytes']==76546048 and 0<job['kernel_peak_job_commit_bytes']<=76546048,
                'invalid job')
        require(all(digest(clone/k)==hashes[k] for k in files),'diagnostic changed checkpoint')
        scores, scanned, visible, demands = [],0,0,0
        with (clone/'answers.csv').open() as f:
            for i,row in enumerate(csv.reader(f)):
                ordinal,seq,rows,count,blocks = map(int,row[:5])
                require(i==ordinal and seq==checkpoint and rows>0 and count==(rows if mode=='on' else 0),
                        'view or coverage mismatch')
                returned = set()
                for item in row[5:]:
                    key,ver = map(int,item.split(':'))
                    require(ver==versions.get(key,0) and (key in versions or 1<=key<=1000000), 'wrong version')
                    returned.add(key)
                require(len(returned)==10, 'incomplete')
                scores.append(len(returned.intersection(exact[i]))/10)
                scanned += count
                visible += rows
                demands += blocks
        require(len(scores)==512, 'missing output')
        result[mode] = dict(recall=sum(scores)/512,coverage=scanned/visible,demands=demands/512,
                            peak=job['kernel_peak_job_commit_bytes'],scores=scores)
    result['loss'] = result['off']['recall']-result['on']['recall']
    result['pass'] = result['loss']<=.005
    dump(out/'result.json',result)
    require(all(digest(run/k)==hashes[k] for k in files),'changed source')
    print('diagnostic',checkpoint,result['loss'])


if __name__=='__main__':
    run_probe(Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3]))
