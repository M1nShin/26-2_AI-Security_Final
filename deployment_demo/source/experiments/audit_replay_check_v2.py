#!/usr/bin/env python3
"""Read-only evaluation of deployed component diagnostics on recorded Rural telemetry."""
import argparse, collections, gzip, hashlib, json, math, sys, tarfile
from pathlib import Path

RECORDING_SHA='248fda7c9484e7ca376e30c3a2b0883a700b6be74cb4a66770b3b6350e9771dc'
REPLAY_SHA='ec4f9d6d7d73ee8e2b4066ef5a21821990178e22f8e794610fb6952c423082b0'
FILES={'audit_server.py':'b22203b67217a02902c2ea5307bf8407559385119f7c254f768d9cf146968231','audit-reference.json':'52f609a9cfa59428412af5926affdaa56a19d2c92ae5cf39047089f0e28d8a7f','replay-catalog.json':'9b1f7d25290d9c8bf3a028328664a32a1e42a0cb87d2803608348abf1368f1b3'}

def require(ok,message):
    if not ok: raise ValueError(message)

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def unique(pairs):
    d={}
    for k,v in pairs:
        require(k not in d,'Duplicate JSON key: '+k);d[k]=v
    return d

# Verified against the original Rural data-point-map.json. These two points
# have no dashboard baseline, but belong to the 1,582-point SCADA inventory.
EXTRA_MEASUREMENTS = {
    'external_grid.0:active_power': {'value': 0.0, 'unit': 'WATT', 'point_id': '103.10090'},
    'external_grid.0:reactive_power': {'value': 0.0, 'unit': 'VAR', 'point_id': '103.10100'},
}

def snapshot(row,idx,audit):
    state=row['state'];stamp=row['timestamp'];baseline=audit.REF['baseline'];elements={}
    require(len(baseline)==1580 and not (baseline.keys() & EXTRA_MEASUREMENTS.keys()),'Unexpected audit reference inventory')
    measurements={**baseline, **EXTRA_MEASUREMENTS}
    missing=measurements.keys()-state.keys()
    require(not missing,f'Recording row {idx}: missing monitored measurements: {sorted(missing)}')
    for k,b in measurements.items():
        el,attr=k.split(':',1);v=state[k]
        if type(b['value']) is bool:
            require(type(v) in (bool,int) and v in (0,1),f'Recording row {idx}: invalid binary field {k}');v=bool(v)
        else:require(type(v) in (int,float) and math.isfinite(v),f'Recording row {idx}: invalid numeric field {k}')
        elements.setdefault(el,{'MEASUREMENT':{}})['MEASUREMENT'][attr]={'value':v,'unit':b['unit'],'point_id':b['point_id'],'received_at':stamp}
    # Compatibility envelope only, never written to the live collector directory.
    return {'scenario_id':'03','source':'ccx_notifications','status':'ready','stale':False,'error':None,'inventory_sha256':audit.INV,'sample_time':stamp,'run_id':'isolated-audit-replay','sequence':idx,'diagnostics':{'observed_points':len(measurements)},'elements':elements}

def evaluate(recording, labels, audit, output):
    max_row=max(labels)
    targets={str(e['id']):{t['component'] for t in e['targets']} for e in audit.CAT['events']}
    counts=collections.Counter();groups={};normal=collections.Counter();matched=set();last=None;raw_sizes=collections.Counter()
    with gzip.open(recording,'rt',encoding='utf-8-sig') as src, (output/'component-evidence.jsonl').open('x') as dst:
        for idx,line in enumerate(src,1):
            if idx>max_row:break
            if idx not in labels:continue
            row=json.loads(line,object_pairs_hook=unique);lab=labels[idx]
            require(abs(row['timestamp']-lab['recorded_timestamp'])<1e-6 and row['malicious']==lab['raw_label'],f'Record mismatch at {idx}')
            require(last is None or idx>last,'Nonmonotonic recording');last=idx;matched.add(idx)
            raw_sizes[len(row['state'])]+=1
            o=snapshot(row,idx,audit);require(audit.fresh(o,o['sample_time']),'Fixture rejected')
            rows=audit.indicators(o,o['sample_time']);components={r['component'] for r in rows};counts['matched_rows']+=1
            phase='malicious' if lab['malicious'] else 'context' if lab['context'] else 'recovery'
            counts[phase]+=1;counts[phase+'_with_indicators']+=bool(rows)
            if lab['event'] is not None:
                e=str(lab['raw_label']);known=targets.get(e,set());g=groups.setdefault(e,{'known_targets':sorted(known),'samples':0,'samples_with_indicators':0,'alarm_samples':0,'alarm_samples_with_indicators':0,'target_hits':collections.Counter(),'component_hits':collections.Counter(),'alarm_onset_evidence':None})
                g['samples']+=1;g['samples_with_indicators']+=bool(rows);g['alarm_samples']+=bool(lab['alarm_active']);g['alarm_samples_with_indicators']+=bool(lab['alarm_active'] and rows)
                g['component_hits'].update(components);g['target_hits'].update(known&components)
                if lab['alarm_start']:g['alarm_onset_evidence']={'row':idx,'score':lab['score'],'indicator_count':len(rows),'known_targets_flagged':sorted(known&components),'components':sorted(components)}
            else:normal.update(components)
            # Retain all scored rows, even if no indicators. Receipt times are not observed in this recording.
            if lab['status']=='scored':
                for r in rows:r.pop('received_at',None);r.pop('receipt_age_s',None)
                dst.write(json.dumps({'recorded_row':idx,'recorded_timestamp':row['timestamp'],'phase':phase,'event':lab['event'],'raw_label':lab['raw_label'],'score':lab['score'],'alarm_active':lab['alarm_active'],'indicators':rows},allow_nan=False)+'\n')
    require(matched==labels.keys(),'Incomplete recording match')
    return {'status':'complete','mode':'recorded_component_evaluation','recording_sha256':RECORDING_SHA,'replay_sha256':REPLAY_SHA,'rules_version':'audit-v1','receipt_times_available':False,'inventory':{'raw_state_field_counts':dict(raw_sizes),'validated_monitoring_points':1582,'diagnostic_reference_fields':1580,'unreferenced_measurements':sorted(EXTRA_MEASUREMENTS)},'counts':dict(counts),'events':groups,'normal_component_hits':normal}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--recording',type=Path,required=True);p.add_argument('--replay',type=Path,required=True);p.add_argument('--deployment',type=Path,default=Path.home()/'sherlock-deploy-v3.1');p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args()
    out=a.output_dir.resolve();require(out.is_relative_to(Path.home().resolve()/'sherlock-runs') and not out.exists(),'Use a new output directory under ~/sherlock-runs')
    for f,h in FILES.items():require(sha(a.deployment/f)==h,'Deployment checksum mismatch: '+f)
    require(sha(a.replay)==REPLAY_SHA,'Replay archive checksum mismatch')
    print('Verifying original recording...',flush=True);require(sha(a.recording)==RECORDING_SHA,'Recording checksum mismatch')
    sys.path.insert(0,str(a.deployment.resolve()));import audit_server as audit
    with tarfile.open(a.replay,'r:gz') as t:
        f=t.extractfile('operational-replay01/labels-and-results.jsonl');labels={}
        for line in f:
            r=json.loads(line,object_pairs_hook=unique);i=r['recorded_row'];require(i not in labels,'Duplicate replay row');labels[i]=r
    require(len(labels)==2333 and sum(r['status']=='scored' for r in labels.values())==1793,'Replay count mismatch')
    out.mkdir(parents=True);report=evaluate(a.recording,labels,audit,out);(out/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n');print(json.dumps(report['counts'],indent=2));print('Report:',out/'report.json')

if __name__=='__main__':main()
