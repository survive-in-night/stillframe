"""Stable gallery sequencing. Pixels are sampled from local previews only."""
import hashlib
import json
from PIL import Image

def palette(path):
    with Image.open(path) as image:
        image.draft('RGB', (32, 32))
        swatches = image.convert('RGB').resize((32, 32)).quantize(colors=3)
        colors = swatches.getpalette()
        return [colors[3*i:3*i+3] for _, i in sorted(swatches.getcolors(), reverse=True)]

def penalty(a,b):
    if not a or not b:
        return 0
    visual = (a['hash'] ^ b['hash']).bit_count() if a['hash'] is not None and b['hash'] is not None else 64
    score = 4 * max(0, 1 - visual/20)
    if a['scene'] and a['scene']==b['scene']:
        score += 1
    if a['color'] and b['color']:
        distance=min(sum(abs(x-y) for x,y in zip(a['color'][0],rgb)) for rgb in b['color'][:2])
        score += 0.6*max(0,1-distance/210)
    return score

def mixed_order(photos, previous):
    by_id={p['id']:p for p in photos}
    result=[by_id[k] for k in previous if k in by_id]
    old=set(previous)
    new=[p for p in photos if p['id'] not in old]
    # Keep short, contiguous scenes together; split extended runs into smaller units.
    units=[]
    for p in new:
        if units and len(units[-1])<3 and p['scene'] and p['scene']==units[-1][-1]['scene'] and penalty(p,units[-1][-1])<2:
            units[-1].append(p)
        else:
            units.append([p])
    for unit in units:
        n=len(result)
        seed=int.from_bytes(hashlib.sha256(unit[0]['id'].encode()).digest()[:4],'big')
        slots=range(n+1) if n<32 else sorted({0,n,*((seed+j*(n+1)//32)%(n+1) for j in range(32))})
        def cost(i):
            score=0
            for offset,weight in ((1,1),(2,.65),(3,.45),(4,.3),(5,.2),(6,.15)):
                if i>=offset:score+=weight*penalty(unit[0],result[i-offset])
                if i+offset<=n:score+=weight*penalty(unit[-1],result[i+offset-1])
            # Avoid inserting into an established short action sequence.
            if 0<i<n and result[i-1]['scene'] and result[i-1]['scene']==result[i]['scene'] and penalty(result[i-1],result[i])<2:
                score+=4
            # Normalize available neighbors so the ends aren't always preferred.
            norm=sum(w*((i>=d)+(i+d<=n)) for d,w in enumerate((1,.65,.45,.3,.2,.15),1))
            return score/max(1,norm),abs(i-seed%(n+1))
        slot=min(slots,key=cost)
        result[slot:slot]=unit
    return [p['id'] for p in result]

def gallery_order(c,gid,photos,config,root):
    ready=[p for p in photos if p['state']=='ready']
    key=json.dumps([config.get('mix_version',''),config.get('edition',''),config.get('mode'),sorted((k,v['rank']) for k,v in config.get('pins',{}).items() if 'rank' in v)])
    row=c.execute('select config,ids from mosaic_orders where gallery=?',(gid,)).fetchone()
    previous=json.loads(row[1]) if row and row[0]==key else []
    ids={p['id'] for p in ready}
    if row and row[0]==key and set(previous)==ids:return previous
    records=[]
    new_palettes=[]
    cached=dict(c.execute('select photo,revision || char(10) || colors from photo_palettes where photo in (select id from photos where gallery=?)',(gid,)))
    for p in sorted(ready,key=lambda p:(p.get('capture') or '',p['position'],p['id'])):
        rev=p['revision'] or p['id']
        value=cached.get(p['id'],'').partition('\n')
        if value[0]==rev:colors=json.loads(value[2])
        else:
            try:colors=palette(root/'previews'/rev)
            except OSError:colors=[]
            new_palettes.append((p['id'],rev,json.dumps(colors)))
        records.append(dict(id=p['id'],hash=int(p['visual'],16) if p['visual'] else None,color=colors,scene=p.get('scene','')))
    order=mixed_order(records,previous)
    if not previous and config.get('mode')=='soft':
        pins=config.get('pins',{})
        anchors=sorted((pins[k]['rank'],k) for k in order if pins.get(k,{}).get('rank') is not None)
        locked={k for _,k in anchors}
        order=[k for k in order if k not in locked]
        for rank,k in anchors:order.insert(min(len(order),int(rank)),k)
    c.executemany('insert or replace into photo_palettes values(?,?,?)',new_palettes)
    c.execute('insert or replace into mosaic_orders values(?,?,?)',(gid,key,json.dumps(order)))
    return order
