"""Read subscription windows via Claude Code's local /usage command."""
import calendar
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from zoneinfo import ZoneInfo

class UnsupportedUsage(RuntimeError):
    """The CLI did not confirm an inference-free local usage command."""

MONTHS = {name.lower(): i for i,name in enumerate(calendar.month_abbr) if name}
# Claude Code renders reset dates in English, with the account's IANA time zone.
RESET = re.compile(r'resets\s+([A-Za-z]{3})\s+(\d{1,2}),\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*\(([^)]+)\)', re.I)
WINDOWS = {
    '5h': re.compile(r'^Current session:\s*([\d.]+)%\s*used\b(.*)$', re.I | re.M),
    '7d': re.compile(r'^Current week\s*\(all models\):\s*([\d.]+)%\s*used\b(.*)$', re.I | re.M),
}

def reset_epoch(text, now, max_hours):
    m = RESET.search(text)
    if not m: return None
    mo,day,hour,minute,ampm,zone = m.groups()
    try:
        zone = ZoneInfo(zone.strip())
        local = dt.datetime.fromtimestamp(now, zone)
        month = MONTHS[mo.lower()]
        hour = int(hour)
        if not 1<=hour<=12: return None
        hour = hour%12+(12 if ampm.lower()=='pm' else 0)
        candidates = []
        # Try adjacent year for Dec/Jan rollover. A past reset must not
        # become a fictitious reset next year.
        for year in (local.year-1,local.year,local.year+1):
            try:
                base=dt.datetime(year,month,int(day),hour,int(minute or 0),tzinfo=zone)
                for fold in (0,1):
                    stamp=base.replace(fold=fold).timestamp()
                    if now-60 <= stamp <= now+max_hours*3600+300:
                        candidates.append(stamp)
            except ValueError: pass
        return min(candidates) if candidates else None
    except (ValueError,KeyError,OverflowError,OSError):
        return None

def parse_usage(raw, now):
    # Never accept a model answer or a paid/inference-bearing response.
    if not isinstance(raw,dict) or raw.get('local_command') != 'usage':
        raise UnsupportedUsage('CLI nao confirmou /usage local; consultas suspensas.')
    if any(type(raw.get(k)) not in (int,float) or raw[k]!=0 for k in ('num_turns','total_cost_usd','duration_api_ms')):
        raise UnsupportedUsage('CLI reportou inferencia ou custo; consultas suspensas.')
    tokens=raw.get('usage',{})
    if not isinstance(tokens,dict) or any(type(tokens.get(k)) not in (int,float) or tokens[k]!=0 for k in ('input_tokens','output_tokens','cache_creation_input_tokens','cache_read_input_tokens')):
        raise UnsupportedUsage('CLI nao confirmou zero tokens; consultas suspensas.')
    if raw.get('is_error') or raw.get('subtype')!='success':
        raise RuntimeError('Claude Code retornou erro em /usage.')
    text=raw.get('result')
    if not isinstance(text,str): raise RuntimeError('Resposta /usage sem texto')
    windows={}
    for label,rx in WINDOWS.items():
        m=rx.search(text)
        if not m: continue
        used=float(m.group(1))
        if not math.isfinite(used) or not 0<=used<=100: continue
        reset=reset_epoch(m.group(2),now,5 if label=='5h' else 168)
        # Strict: do not display a window whose reset passed or is unknown.
        if reset is not None and reset>now:
            windows[label]={'remaining':100-used,'reset_at':reset}
    if not windows: raise RuntimeError('Limites /usage ausentes, vencidos ou formato desconhecido.')
    return {'windows':windows,'at':now,'state':'ok'}

def read_usage(override=None):
    binary = override or shutil.which('claude.exe') or shutil.which('claude.cmd') or shutil.which('claude')
    if not binary: raise RuntimeError('Claude CLI nao encontrado. Use --claude com o caminho do executavel.')
    binary=os.path.abspath(binary)
    args=[binary,'-p','/usage','--output-format','json','--no-session-persistence']
    if os.name=='nt' and binary.lower().endswith(('.cmd','.bat')):
        # Quote the command for cmd; all arguments except the user-selected
        # executable path are fixed and contain no shell metacharacters.
        if any(c in binary for c in ('%','!','"','\n','\r','&','|','<','>','^')):
            raise RuntimeError('Caminho de shim nao suportado; use --claude com claude.exe.')
        args=[os.environ.get('COMSPEC','cmd.exe'),'/d','/s','/c','"'+subprocess.list2cmdline(args)+'"']
    with tempfile.TemporaryDirectory(prefix='quotabar-') as cwd:
        # Avoid project-specific configuration; global CLI hooks still apply.
        proc=subprocess.run(args,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                            encoding='utf-8',errors='replace',timeout=45,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if proc.returncode!=0: raise RuntimeError('Claude CLI retornou codigo '+str(proc.returncode))
    try: raw=json.loads(proc.stdout)
    except ValueError: raise RuntimeError('Claude CLI nao retornou JSON valido') from None
    return parse_usage(raw,dt.datetime.now().timestamp())
