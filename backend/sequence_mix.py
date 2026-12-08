"""Stable gallery sequencing. Pixels are sampled from local previews only."""
import hashlib
import json
import re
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

def opening_photo(photos, cover):
    if any(p['id'] == cover for p in photos):
        return cover
    rated = [p for p in photos if p.get('importance', 0) > 0]
    if rated:
        return max(rated, key=lambda p: (p['importance'], -p['position']))['id']


def opening_sequence(photos, opener, references, is_anchor):
    """Choose representative frames, balancing subject relevance with variation."""
    candidates = [p for p in photos if not is_anchor(p['id'])]
    selected = [p for p in candidates if p['id'] == opener]
    hashes = {p['id']: int(p['visual'], 16) for p in candidates if p.get('visual')}
    def scene_words(photo):
        words = re.findall(r"[^\W\d_]+", (photo.get('scene') or '').casefold())
        stop = {'the', 'and', 'with', 'for', 'from', 'their', 'holding', 'during'}
        return {word.removesuffix('ing') if len(word)>5 else word
                for word in words if len(word)>2 and word not in stop}
    descriptions = {p['id']:scene_words(p) for p in candidates}
    def score(photo):
        pid = photo['id']
        relevance = max(photo.get('subject_priority', 0), 0.8 if pid in references else 0)
        repetition = 0
        for other in selected:
            distance = 64
            if pid in hashes and other['id'] in hashes:
                distance = (hashes[pid] ^ hashes[other['id']]).bit_count()
            same_scene = bool(photo.get('scene') and photo['scene'] == other.get('scene'))
            words, others = descriptions[pid], descriptions[other['id']]
            overlap = len(words & others) / max(1,min(len(words),len(others)))
            near = abs(photo['position'] - other['position']) <= 2
            repetition = max(repetition, 3 * max(0, 1 - distance / 24) + 0.8 * same_scene + overlap + 0.25 * near)
        return 2 * relevance + photo.get('importance', 0) - repetition, -photo['position'], pid

    remaining = [p for p in candidates if p['id'] != opener]
    if not any(p.get('importance') or p.get('subject_priority') or p['id'] in references for p in remaining):
        return [p['id'] for p in selected]
    while remaining and len(selected) < 6:
        best = max(remaining, key=score)
        selected.append(best)
        remaining.remove(best)
    return [p['id'] for p in selected]


def gallery_order(c,gid,photos,config,root,cover=None):
    ready=[p for p in photos if p['state']=='ready']
    key=json.dumps(['diverse-opening',config.get('mix_version',''),config.get('edition',''),config.get('mode'),sorted((k,v['rank']) for k,v in config.get('pins',{}).items() if 'rank' in v)])
    opener=opening_photo(ready,cover)
    row=c.execute('select config,ids from mosaic_orders where gallery=?',(gid,)).fetchone()
    previous=json.loads(row[1]) if row and row[0]==key else []
    ids={p['id'] for p in ready}
    pins=config.get('pins',{}) if config.get('mode')=='soft' else {}
    def is_anchor(pid):
        return pins.get(pid,{}).get('rank') is not None
    # Reserve the first unanchored position. A pinned opener obeys its own rank.
    opening=opening_sequence(ready,opener,set(config.get('subject_refs',[])),is_anchor)
    if row and row[0]==key and set(previous)==ids:
        if [pid for pid in previous if not is_anchor(pid)][:len(opening)]==opening:return previous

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
    if opening:
        movable=[pid for pid in order if not is_anchor(pid) and pid not in opening]
        slots=iter([*opening,*movable])
        order=[pid if is_anchor(pid) else next(slots) for pid in order]
    c.executemany('insert or replace into photo_palettes values(?,?,?)',new_palettes)
    c.execute('insert or replace into mosaic_orders values(?,?,?)',(gid,key,json.dumps(order)))
    return order
