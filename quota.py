"""Normalize quota snapshots; no secrets, prompts or inferred quota values."""
def codex_snapshot(packet, now):
    windows = {}
    for key,label in [('primary','5h'),('secondary','7d')]:
        w = packet.get(key)
        if not isinstance(w,dict): continue
        mins = w.get('minutes')
        if mins not in (300,10080): continue
        label = '5h' if mins==300 else '7d'
        p,r = w.get('remaining'),w.get('reset')
        if type(p) in (int,float) and 0 <= p <= 100:
            windows[label]={'remaining':p,'reset_at':now+r if isinstance(r,(int,float)) and r>0 else None}
    return {'windows':windows,'at':now,'state':'ok' if windows else 'missing'}

def value(snapshot,label,now):
    w=snapshot.get('windows',{}).get(label)
    if not w or (w.get('reset_at') is not None and w['reset_at']<=now): return None
    return round(w['remaining'])

def choose_gap(left,right,occupied,offset=95,min_width=250,max_width=350):
    """Find a free span in the left portion, leaving padding around controls."""
    start=left+offset
    for a,b in sorted(occupied):
        a,b=a-8,b+8
        if b<=start: continue
        if a-start>=min_width: return (start,min(max_width,a-start))
        if a<right: start=max(start,b)
        if start>=right: return None
    return (start,min(max_width,right-start)) if right-start>=min_width else None
