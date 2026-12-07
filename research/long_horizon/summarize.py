import json,collections,sys,glob
for f in sys.argv[1:]:
    D=[json.loads(l) for l in open(f)]
    print(f'\n##### {f}  n={len(D)}  decisions {dict(collections.Counter(d["decision"] for d in D))}')
    Fs=sorted({d['F'] for d in D})
    for K in (5,20):
        for ev in ['keep_all','evict_prose','evict_ledger','evict_tagged']:
            cells=[]
            for F in Fs:
                x=[d for d in D if d['K']==K and d['F']==F and d['evidence']==ev and d.get('recall') is not None]
                if not x: cells.append('n/a'.ljust(26)); continue
                rv=sum(d['decision']=='reverify' for d in x); rc=sum(d['recall'] for d in x)/len(x); tk=sum(d['input_tokens'] for d in x)/len(x)/1000
                cells.append(f'rv {rv}/{len(x)} rec {rc:.3f} {tk:4.0f}k'.ljust(26))
            print(f'  K={K:<2} {ev:13s}', ' '.join(cells))
    low=[d for d in D if d.get('recall') is not None and d['recall']<0.95]
    print('  trials with recall <0.95:',len(low))
