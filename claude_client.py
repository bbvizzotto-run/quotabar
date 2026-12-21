"""Read subscription limits via Claude Code's local /usage command.

`claude -p /usage` is handled locally by the CLI: no model turn, zero tokens.
Every response is checked for that; if the CLI ever answers with inference
the caller must stop polling (UnsupportedUsage).
"""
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


MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name}
# "resets Dec 21, 3:30pm (America/Sao_Paulo)" -- date and zone are optional.
RESET_AT = re.compile(
    r'resets\s+(?:([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s*(?:at\s+)?)?'
    r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*(?:\(([^)]+)\))?', re.I)
# "resets in 2h 10m" / "resets in 3d 4h"
RESET_IN = re.compile(r'resets\s+in\s+(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?', re.I)
LINE = re.compile(r'^\s*(Current [^:\n]+):\s*([\d.]+)%\s*used\b(.*)$', re.I | re.M)


def _label(name):
    n = name.lower()
    if 'session' in n:
        return '5h'
    if 'week' in n and ('all models' in n or '(' not in n):
        return '7d'
    return None


def reset_epoch(text, now, max_hours):
    """Epoch of the reset mentioned in text, or None if absent/implausible."""
    m = RESET_IN.search(text)
    if m and any(m.groups()):
        d, h, mi = (int(x or 0) for x in m.groups())
        return now + d * 86400 + h * 3600 + mi * 60
    m = RESET_AT.search(text)
    if not m:
        return None
    mo, day, hour, minute, ampm, zone = m.groups()
    try:
        tz = ZoneInfo(zone.strip()) if zone else dt.datetime.now().astimezone().tzinfo
        hour = int(hour)
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm.lower() == 'pm' else 0)
        minute = int(minute or 0)
        local = dt.datetime.fromtimestamp(now, tz)
        if mo:
            month = MONTHS.get(mo[:3].lower())
            if not month:
                return None
            dates = []
            for year in (local.year - 1, local.year, local.year + 1):  # Dec/Jan rollover
                try:
                    dates.append(dt.date(year, month, int(day)))
                except ValueError:
                    pass
        else:
            dates = [local.date() + dt.timedelta(days=i) for i in range(-1, max_hours // 24 + 2)]
        lo, hi = now - 60, now + max_hours * 3600 + 300
        stamps = [dt.datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz).timestamp() for d in dates]
        stamps = [s for s in stamps if lo <= s <= hi]
        return min(stamps) if stamps else None
    except (ValueError, KeyError, OverflowError, OSError):
        return None


def check_local(raw):
    """Refuse anything that is not the zero-cost local /usage command."""
    if not isinstance(raw, dict) or raw.get('local_command') != 'usage':
        raise UnsupportedUsage('CLI nao confirmou /usage local; consultas suspensas.')
    if any(type(raw.get(k)) not in (int, float) or raw[k] != 0
           for k in ('num_turns', 'total_cost_usd', 'duration_api_ms')):
        raise UnsupportedUsage('CLI reportou inferencia ou custo; consultas suspensas.')
    tokens = raw.get('usage', {})
    if not isinstance(tokens, dict) or any(tokens.get(k, 0) != 0 for k in
            ('input_tokens', 'output_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')):
        raise UnsupportedUsage('CLI reportou tokens; consultas suspensas.')


def parse_usage(raw, now):
    check_local(raw)
    if raw.get('is_error') or raw.get('subtype') != 'success':
        raise RuntimeError('Claude Code retornou erro em /usage.')
    text = raw.get('result')
    if not isinstance(text, str):
        raise RuntimeError('Resposta /usage sem texto')
    windows, extra = {}, []
    for name, pct, rest in LINE.findall(text):
        try:
            used = float(pct)
        except ValueError:
            continue
        if not math.isfinite(used) or not 0 <= used <= 100:
            continue
        label = _label(name)
        reset = reset_epoch(rest, now, 5 if label == '5h' else 168)
        if reset is None and re.search(r'\bresets\b', rest, re.I) and (RESET_AT.search(rest) or RESET_IN.search(rest)):
            continue  # a reset that already passed: reading is from an old window
        entry = {'remaining': 100 - used, 'reset_at': reset}
        if label and label not in windows:
            windows[label] = entry
        else:
            extra.append({'name': name.strip(), **entry})
    if not windows:
        first = text.strip().splitlines()[0][:120] if text.strip() else 'resposta vazia'
        raise RuntimeError('Limites nao encontrados em /usage: ' + first)
    return {'windows': windows, 'extra': extra, 'at': now, 'state': 'ok'}


def _command(override):
    binary = override or shutil.which('claude.exe') or shutil.which('claude.cmd') or shutil.which('claude')
    if not binary:
        raise RuntimeError('Claude CLI nao encontrado. Use --claude com o caminho do executavel.')
    binary = os.path.abspath(binary)
    args = [binary, '-p', '/usage', '--output-format', 'json', '--no-session-persistence']
    if os.name == 'nt' and binary.lower().endswith(('.cmd', '.bat')):
        if any(c in binary for c in '%!"\n\r&|<>^'):
            raise RuntimeError('Caminho de shim nao suportado; use --claude com claude.exe.')
        args = [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/s', '/c', '"' + subprocess.list2cmdline(args) + '"']
    return args


def read_usage(override=None):
    args = _command(override)
    kwargs = {}
    if os.name == 'nt':
        # No console window for the CLI nor for anything it spawns.
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs = {'startupinfo': si, 'creationflags': subprocess.CREATE_NO_WINDOW}
    with tempfile.TemporaryDirectory(prefix='quotabar-') as cwd:
        # Run outside any project so project settings/hooks do not apply.
        proc = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding='utf-8', errors='replace',
                              timeout=60, **kwargs)
    try:
        raw = json.loads(proc.stdout)
    except ValueError:
        err = (proc.stderr or proc.stdout or '').strip().splitlines()
        raise RuntimeError('Claude CLI falhou (codigo %s): %s' % (proc.returncode, err[-1][:160] if err else 'sem saida')) from None
    return parse_usage(raw, dt.datetime.now().timestamp())
