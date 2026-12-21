"""Normalize quota snapshots; no secrets, prompts or inferred quota values."""
import math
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

def reset_countdown(snapshot,label,now,full=False):
    """Time until a confirmed reset, rounded up to the next minute."""
    w=snapshot.get('windows',{}).get(label)
    reset=w.get('reset_at') if isinstance(w,dict) else None
    if isinstance(reset,bool) or not isinstance(reset,(int,float)) or not math.isfinite(reset): return None
    seconds=reset-now
    if seconds<=0: return None
    if seconds<60: return '<1m'
    minutes=math.ceil(seconds/60)
    days, remainder=divmod(minutes,24*60)
    hours, minutes=divmod(remainder,60)
    if full:
        return f'{days}d {hours}h {minutes}m' if days else f'{hours}h {minutes}m' if hours else f'{minutes}m'
    if days: return f'{days}d{hours:02d}h'
    if hours: return f'{hours}h{minutes:02d}m'
    return f'{minutes}m'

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
