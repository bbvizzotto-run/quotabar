"""QuotaBar: small always-on-top widget with Codex and Claude usage limits. Windows, Python 3.9+."""
import argparse
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes

from quota import codex_snapshot, value, reset_countdown
from claude_client import read_usage, UnsupportedUsage
from codex_client import Codex, normalize
from windows_layout import (monitors, select_monitor, clamp, default_position,
                            monitor_at, load_settings, save_settings)

VERSION = '0.5.0'
SERVICES = ('Codex', 'Claude')
LABELS = ('5h', '7d')


# ---------------------------------------------------------------- data threads

class Poller(threading.Thread):
    """Calls fetch() every `interval` s and posts (name, snapshot|None, error, fatal)."""

    def __init__(self, name, fetch, interval, out, stop, close=None):
        super().__init__(daemon=True)
        self.svc, self.fetch, self.interval = name, fetch, interval
        self.out, self.stop, self.close = out, stop, close
        self.wake = threading.Event()

    def run(self):
        delay = self.interval
        try:
            while not self.stop.is_set():
                try:
                    self.out.put((self.svc, self.fetch(), None, False))
                    delay = self.interval
                except UnsupportedUsage as exc:
                    self.out.put((self.svc, None, str(exc), True))
                    return
                except Exception as exc:  # keep last good data, retry with backoff
                    self.out.put((self.svc, None, str(exc) or type(exc).__name__, False))
                    delay = min(900, max(self.interval, delay * 2))
                self.wake.wait(delay)
                self.wake.clear()
        finally:
            if self.close:
                self.close()


def codex_fetcher(override):
    state = {'cli': None, 'id': 0}

    def close():
        if state['cli']:
            try:
                state['cli'].close()
            except Exception:
                pass
        state['cli'] = None

    def fetch():
        try:
            if state['cli'] is None:
                state['cli'] = Codex(override)
            state['id'] += 1
            raw = state['cli'].request(state['id'], 'account/rateLimits/read')
            return codex_snapshot(normalize(raw), time.time())
        except Exception:
            close()
            raise
    return fetch, close


def demo_fetcher(a, b, c, d):
    def fetch():
        now = time.time()
        return {'windows': {'5h': {'remaining': a, 'reset_at': now + b},
                            '7d': {'remaining': c, 'reset_at': now + d}}, 'at': now, 'state': 'demo'}
    return fetch


# ---------------------------------------------------------------- win32 helpers

u32 = ctypes.windll.user32 if os.name == 'nt' else None
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x4, 0x10, 0x40


def setup_win32():
    try:
        u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        pass
    u32.GetParent.argtypes = [wintypes.HWND]
    u32.GetParent.restype = wintypes.HWND
    u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.GetWindowLongW.restype = ctypes.c_long
    u32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    u32.MonitorFromPoint.restype = wintypes.HANDLE


def monitor_scale(work):
    """DPI scale of the monitor holding the work area (1.0 at 96 dpi)."""
    try:
        pt = wintypes.POINT((work[0] + work[2]) // 2, (work[1] + work[3]) // 2)
        mon = u32.MonitorFromPoint(pt, 2)
        x, y = wintypes.UINT(), wintypes.UINT()
        if ctypes.windll.shcore.GetDpiForMonitor(mon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
            return max(1.0, x.value / 96)
    except (AttributeError, OSError):
        pass
    return 1.0


def dark_theme():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
            return not winreg.QueryValueEx(k, 'SystemUsesLightTheme')[0]
    except OSError:
        return True


THEMES = {
    True: dict(bg='#1e2228', fg='#eef1f5', dim='#7d8794', track='#3a424d',
               good='#5fcf94', warn='#e0b040', bad='#ef6b6b'),
    False: dict(bg='#eef2f7', fg='#1f2d3d', dim='#8592a3', track='#cfd8e3',
                good='#1b8a52', warn='#b7800c', bad='#d04545'),
}


# ---------------------------------------------------------------- widget

class Widget:
    def __init__(self, args, settings):
        self.args, self.settings = args, settings
        self.inbox, self.stop = queue.Queue(), threading.Event()
        self.data = {n: {'snap': None, 'error': None, 'fatal': False, 'ok_at': None} for n in SERVICES}
        self.interval = {'Codex': args.interval, 'Claude': args.claude_interval}
        self.positions = settings.get('positions') if isinstance(settings.get('positions'), dict) else {}
        self.monitor_sel = args.monitor or settings.get('monitor', 'secondary')
        self.details = None
        self.drag = None
        self.menu_open = False
        self.cache = {}
        self.shown = False

        self.root = root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.title('QuotaBar')
        root.attributes('-topmost', True)
        self.canvas = tk.Canvas(root, highlightthickness=0, bd=0)
        self.canvas.pack(fill='both', expand=True)
        self.dark = dark_theme()

        c = self.canvas
        c.bind('<ButtonPress-1>', self.on_press)
        c.bind('<B1-Motion>', self.on_motion)
        c.bind('<ButtonRelease-1>', self.on_release)
        c.bind('<Button-3>', self.on_menu)
        self.menu = m = tk.Menu(root, tearoff=0)
        m.add_command(label='Detalhes', command=self.show_details)
        m.add_command(label='Atualizar agora', command=self.refresh_now)
        m.add_separator()
        m.add_command(label='Mover para tela principal', command=lambda: self.switch_monitor('primary'))
        m.add_command(label='Mover para tela secundária', command=lambda: self.switch_monitor('secondary'))
        m.add_command(label='Repor posição', command=self.reset_position)
        m.add_separator()
        m.add_command(label='Sair', command=self.quit)
        root.protocol('WM_DELETE_WINDOW', self.quit)

        self.pollers = {}
        if args.demo:
            fetchers = {'Codex': (demo_fetcher(78, 9780, 34, 310860), None),
                        'Claude': (demo_fetcher(12, 4200, 61, 86400), None)}
        else:
            fetchers = {'Codex': codex_fetcher(args.codex),
                        'Claude': (lambda: read_usage(args.claude), None)}
        for name, (fetch, close) in fetchers.items():
            p = Poller(name, fetch, self.interval[name], self.inbox, self.stop, close)
            self.pollers[name] = p
            p.start()

    # ---- geometry
    def place(self, reset=False):
        screens = monitors()
        screen = select_monitor(screens, self.monitor_sel)
        work = screen['work']
        s = monitor_scale(work)
        self.w, self.h = round(self.args.width * s), round(self.args.height * s)
        stored = None if reset else self.positions.get(screen['device'])
        if isinstance(stored, dict) and type(stored.get('x')) is int and type(stored.get('y')) is int:
            self.x, self.y = clamp(work[0] + stored['x'], work[1] + stored['y'], self.w, self.h, work)
        else:
            self.x, self.y = default_position(self.w, self.h, work)
        self.screen = screen
        self.build()
        if self.shown:
            self.root.geometry(f'{self.w}x{self.h}')
            self.apply_pos(size=True)

    def hwnd(self):
        wid = self.root.winfo_id()
        return u32.GetParent(wid) or wid

    def apply_pos(self, size=False):
        flags = SWP_NOACTIVATE | SWP_SHOWWINDOW | (0 if size else SWP_NOSIZE)
        u32.SetWindowPos(self.hwnd(), HWND_TOPMOST, self.x, self.y, self.w, self.h, flags)

    def show(self):
        # Tk geometry cannot express negative virtual-desktop coordinates; Win32 positions it.
        self.root.geometry(f'{self.w}x{self.h}+0+0')
        self.root.update_idletasks()
        h = self.hwnd()
        style = u32.GetWindowLongW(h, -20)  # GWL_EXSTYLE: toolwindow + noactivate, no taskbar button
        u32.SetWindowLongW(h, -20, (style | 0x80 | 0x08000000) & ~0x40000)
        self.root.deiconify()
        self.apply_pos(size=True)
        self.shown = True

    def save_pos(self):
        work = self.screen['work']
        self.positions[self.screen['device']] = {'x': self.x - work[0], 'y': self.y - work[1]}
        self.settings['positions'] = self.positions
        self.settings['monitor'] = self.screen['device']
        save_settings(self.settings)

    def switch_monitor(self, sel):
        self.monitor_sel = sel
        self.settings['monitor'] = select_monitor(monitors(), sel)['device']
        save_settings(self.settings)
        self.place()

    def reset_position(self):
        self.positions.pop(self.screen['device'], None)
        self.settings['positions'] = self.positions
        save_settings(self.settings)
        self.place(reset=True)

    # ---- mouse
    def on_press(self, e):
        self.drag = (e.x_root, e.y_root, self.x, self.y, False)

    def on_motion(self, e):
        if not self.drag:
            return
        px, py, ox, oy, moved = self.drag
        dx, dy = e.x_root - px, e.y_root - py
        if not moved and abs(dx) + abs(dy) < 4:
            return
        self.drag = (px, py, ox, oy, True)
        self.x, self.y = ox + dx, oy + dy
        u32.SetWindowPos(self.hwnd(), None, self.x, self.y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)

    def on_release(self, e):
        if not self.drag:
            return
        moved = self.drag[4]
        self.drag = None
        if not moved:
            self.show_details()
            return
        screens = monitors()
        target = monitor_at(screens, self.x + self.w // 2, self.y + self.h // 2) or self.screen
        if target['device'] != self.screen['device']:
            self.monitor_sel = target['device']
            self.screen = target
            work = target['work']
            self.x, self.y = clamp(self.x, self.y, self.w, self.h, work)
            self.save_pos()
            self.place()  # DPI may differ on the new monitor
            return
        self.x, self.y = clamp(self.x, self.y, self.w, self.h, target['work'])
        self.apply_pos()
        self.save_pos()

    def on_menu(self, e):
        self.menu_open = True
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()
            self.menu_open = False

    def refresh_now(self):
        for name, p in self.pollers.items():
            if not self.data[name]['fatal']:
                p.wake.set()

    def quit(self):
        self.stop.set()
        for p in self.pollers.values():
            p.wake.set()
        self.root.destroy()

    # ---- drawing: items are created once and only reconfigured when they change
    def build(self):
        c, w, h = self.canvas, self.w, self.h
        c.delete('all')
        self.cache.clear()
        self.items = {}
        pad = h * 0.16
        name_w = w * 0.17
        col_w = (w - name_w - pad) / 2
        big = -max(11, round(h * 0.25))
        small = -max(10, round(h * 0.21))
        bar_h = max(3, round(h * 0.09))
        c.create_rectangle(0, 0, w, h, width=0, tags=('bg',))
        c.create_line(name_w + col_w + pad / 2, h * 0.15, name_w + col_w + pad / 2, h * 0.85, tags=('sep',))
        for r, name in enumerate(SERVICES):
            cy = h * (0.27 + 0.46 * r)
            it = {'name': c.create_text(pad, cy, anchor='w', font=('Segoe UI', big, 'bold'))}
            for j, label in enumerate(LABELS):
                x0 = name_w + pad / 2 + j * (col_w + pad / 2)
                lab = c.create_text(x0, cy, anchor='w', text=label, font=('Segoe UI', small))
                bx0, bx1 = x0 + col_w * 0.14, x0 + col_w * 0.38
                track = c.create_rectangle(bx0, cy - bar_h / 2, bx1, cy + bar_h / 2, width=0)
                fill = c.create_rectangle(bx0, cy - bar_h / 2, bx0, cy + bar_h / 2, width=0)
                pct = c.create_text(x0 + col_w * 0.62, cy, anchor='e', font=('Segoe UI', big, 'bold'))
                cd = c.create_text(x0 + col_w - pad * 0.7, cy, anchor='e', font=('Segoe UI', small))
                it[label] = dict(lab=lab, track=track, fill=fill, pct=pct, cd=cd, bx=(bx0, bx1),
                                 by=(cy - bar_h / 2, cy + bar_h / 2))
            self.items[name] = it
        self.render()

    def set(self, item, **kw):
        key = (item, tuple(sorted(kw.items())))
        if self.cache.get(item) != key:
            self.cache[item] = key
            if 'coords' in kw:
                self.canvas.coords(item, *kw.pop('coords'))
            if kw:
                self.canvas.itemconfigure(item, **kw)

    def render(self):
        t = THEMES[self.dark]
        c = self.canvas
        self.set(c.find_withtag('bg')[0], fill=t['bg'])
        self.set(c.find_withtag('sep')[0], fill=t['track'])
        now = time.time()
        for name in SERVICES:
            d, it = self.data[name], self.items[name]
            snap = d['snap']
            old = d['ok_at'] is not None and now - d['ok_at'] > 3 * self.interval[name] + 60
            mark = ' ⚠' if d['fatal'] or (d['error'] and (snap is None or old)) else ''
            self.set(it['name'], text=name + mark, fill=t['warn'] if mark else t['fg'])
            for label in LABELS:
                p = it[label]
                v = value(snap, label, now) if snap else None
                cd = reset_countdown(snap, label, now) if snap else None
                if v is None:
                    color = t['dim']
                elif old:
                    color = t['dim']
                else:
                    color = t['bad'] if v < 15 else t['warn'] if v < 40 else t['good']
                bx0, bx1 = p['bx']
                fx = bx0 + (bx1 - bx0) * (max(0, min(100, v)) / 100 if v is not None else 0)
                self.set(p['lab'], fill=t['dim'])
                self.set(p['track'], fill=t['track'])
                self.set(p['fill'], fill=color, coords=(bx0, p['by'][0], fx, p['by'][1]))
                self.set(p['pct'], text=f'{v}%' if v is not None else ('…' if snap is None and not d['error'] else '—'),
                         fill=color if v is not None else t['dim'])
                self.set(p['cd'], text=cd or '', fill=t['dim'])

    # ---- details window
    def details_text(self):
        now, lines = time.time(), []
        for name in SERVICES:
            d = self.data[name]
            snap = d['snap']
            lines.append(name)
            for label in LABELS:
                v = value(snap, label, now) if snap else None
                w = (snap or {}).get('windows', {}).get(label, {})
                r = w.get('reset_at')
                when = time.strftime('%a %d/%m %H:%M', time.localtime(r)) if r else '—'
                cd = reset_countdown(snap, label, now, full=True) if snap else None
                lines.append(f'   {label}: {str(v) + "% restante" if v is not None else "—"}'
                             f'   renova em {cd or "—"} ({when})')
            for e in (snap or {}).get('extra', []):
                lines.append(f'   {e["name"]}: {round(e["remaining"])}% restante')
            lines.append('   última leitura: ' + (time.strftime('%H:%M:%S', time.localtime(d['ok_at'])) if d['ok_at'] else '—'))
            if d['error']:
                lines.append('   erro: ' + d['error'][:200])
            lines.append('')
        lines.append('Percentuais = parcela restante do limite da assinatura.')
        return '\n'.join(lines)

    def show_details(self):
        if self.details and self.details.winfo_exists():
            self.details.lift()
            return
        self.details = win = tk.Toplevel(self.root)
        win.title('QuotaBar — detalhes')
        win.resizable(False, False)
        lbl = tk.Label(win, justify='left', anchor='nw', padx=16, pady=14, font=('Segoe UI', 10))
        lbl.pack(fill='both', expand=True)

        def tick():
            if win.winfo_exists():
                txt = self.details_text()
                if lbl.cget('text') != txt:
                    lbl.config(text=txt)
                win.after(1000, tick)
        tick()

    # ---- main loop
    def pump(self):
        """Drain poller results; repaint only if something changed."""
        changed = False
        while True:
            try:
                name, snap, err, fatal = self.inbox.get_nowait()
            except queue.Empty:
                break
            d = self.data[name]
            if snap is not None:
                d.update(snap=snap, error=None, ok_at=time.time())
            else:
                d.update(error=err, fatal=fatal)
                print(f'{name}: {err}', flush=True)
            changed = True
        if changed:
            self.render()
        if not self.stop.is_set():
            self.root.after(500, self.pump)

    def slow_tick(self):
        """Every 20 s: countdowns, theme, keep on top."""
        if self.stop.is_set():
            return
        self.dark = dark_theme()
        self.render()
        if not self.menu_open and not self.drag:
            u32.SetWindowPos(self.hwnd(), HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        self.root.after(20000, self.slow_tick)

    def run(self):
        self.place()
        self.show()
        self.pump()
        self.root.after(20000, self.slow_tick)
        self.root.mainloop()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--demo', action='store_true', help='Fictitious values, no queries')
    ap.add_argument('--monitor', help='primary, secondary or display number (1, 2, ...)')
    ap.add_argument('--list-monitors', action='store_true')
    ap.add_argument('--width', type=int, default=400, help='Width at 100%% scale')
    ap.add_argument('--height', type=int, default=52, help='Height at 100%% scale')
    ap.add_argument('--interval', type=int, default=60, help='Codex interval (s)')
    ap.add_argument('--claude-interval', type=int, default=120, help='Claude interval (s, min 60)')
    ap.add_argument('--codex', help='Path to native Codex executable')
    ap.add_argument('--claude', help='Path to Claude CLI executable')
    ap.add_argument('--claude-once', action='store_true', help='Print one Claude reading and exit')
    ap.add_argument('--widget', action='store_true', help=argparse.SUPPRESS)  # legacy, always widget
    args = ap.parse_args()
    if args.claude_once:
        try:
            print(json.dumps(read_usage(args.claude), indent=2))
            return 0
        except Exception as exc:
            print('Claude:', exc, file=sys.stderr)
            return 1
    if os.name != 'nt':
        ap.error('Windows only')
    if not (30 <= args.interval <= 3600 and 60 <= args.claude_interval <= 3600
            and 240 <= args.width <= 900 and 36 <= args.height <= 200):
        ap.error('Invalid size or interval')
    setup_win32()
    if args.list_monitors:
        for i, m in enumerate(monitors(), 1):
            print(f'{i}: {m["device"]} {"primary" if m["primary"] else "secondary"} '
                  f'display={m["display"]} work={m["work"]}')
        return 0
    settings = load_settings()
    try:
        select_monitor(monitors(), args.monitor or settings.get('monitor', 'secondary'))
    except ValueError as exc:
        ap.error(str(exc))
    print(f'QuotaBar v{VERSION}: arraste para mover, clique para detalhes, botão direito para o menu.', flush=True)
    Widget(args, settings).run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
