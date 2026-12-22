"""Read the sealed screen and supplemental detail as separate, immutable sources."""
import hashlib
import json
from pathlib import Path

PARENT_SHA = '447b171a745e43dfffc41050289a15df47101971a00076fe06697b249ff01a20'
EARLY = 'ia ib sa1 sb1 sb2 sa2 sa3 sb3 a0 b0'.split()


def registration(root):
    raw = (root/'registration.json').read_bytes()
    expected = json.loads((root/'registration.sha256.json').read_bytes())['sha256']
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('registration changed')
    return json.loads(raw), expected


def sources(batch):
    reg, _ = registration(batch)
    if 'parent' not in reg:
        return batch, {k: batch for k in reg['commands']}
    parent = Path(reg['parent'])
    prior, sha = registration(parent)
    if not (sha == PARENT_SHA and reg['parent_candidate'] == prior['frozen']
            and prior['order'][:len(EARLY)] == EARLY and reg['order'] == ['da','db']
            and list(reg['commands']) == reg['order'] + prior['conditional_stable'] + prior['conditional_16']
            and (parent/'STOP').is_file() and (parent/'isolation01/verified.json').is_file()):
        raise ValueError('wrong supplemental batch lineage')
    # Never resolve a missing detail case to the isolated DA.
    return parent, {**dict.fromkeys(EARLY, parent), **dict.fromkeys(reg['commands'], batch)}
