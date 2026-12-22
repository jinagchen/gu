"""Read-only negative controls. Mutations below affect only in-memory copies."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys

from initial_graph import read, require, verify
from phase1_audit import check_ledger, gates, terminals, dump
from phase2 import environment, verify_inputs
from phase2_audit import check_switch, demands, read_lines


def negatives(b, run, out):
    cases = []
    def reject(name, fn, *args):
        try:
            fn(*args)
        except (ValueError, KeyError, TypeError, OSError) as error:
            cases.append(dict(case=name, expected='reject', actual='reject', error=str(error)))
            return
        raise AssertionError(name)
    a = environment(b)
    a.seed_sha256 = '0'*64
    reject('wrong source',verify,a)
    trace, queries, writes, receipts, ledger = [list(read_lines(run/(k+'.jsonl'))) for k in
                                             ('trace','queries','writes','receipts','latest-receipts')]
    c = read(run/'counters.json')
    recovery = read(run/'recover.log')
    s = read(b/'evidence'/run.name/'review.json')
    ok = [r for r in queries if r['status']=='ok']
    reject('missing receipt',check_ledger,writes,receipts[:-1],ledger,recovery,len(writes))
    reject('empty recovery',check_ledger,writes,receipts,ledger,{},len(writes))
    reject('missing terminal',terminals,trace,queries[:-1],writes,c)
    reject('switch',check_switch,read(run/'compact.json'),recovery,not ('b' in run.name))
    reject('missing counts',demands,b/'temp',trace,ok,False)
    reject('wrong trace',verify_inputs,run,b/'preflight/240000')
    cfg = read(run/'effective-config.json')
    cfg['index']['manifest_generation'] = '2'
    reject('generation',require,cfg['index']['manifest_generation']=='1','wrong generation')
    require(not gates({**s,'maintenance_errors':1})['clean'],'maintenance errors accepted')
    require(gates({**s,'recall':.84,'mean_ok_only':1})['correct']=='fail','mean replaced')
    dump(out, dict(rejected=cases,maintenance=False,mean_ok_only=False))


if __name__ == '__main__':
    b = Path(sys.argv[1])
    negatives(b,b/'runs/ia',b/'meta/negatives.json')
