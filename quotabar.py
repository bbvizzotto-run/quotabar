"""Windows 11 floating taskbar quota display. Python 3.9+."""
import argparse
import ctypes
from ctypes import wintypes
import os, queue, sys, threading, time
import tkinter as tk
from quota import codex_snapshot,value,choose_gap
from claude_client import read_usage, UnsupportedUsage
from codex_client import Codex,normalize

EMPTY={'windows':{},'at':None,'state':'missing'}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--demo',action='store_true')
    ap.add_argument('--manual-layout',action='store_true',help='Fixed position over left taskbar gap; verify no overlap')
    ap.add_argument('--offset',type=int,default=100)
    ap.add_argument('--width',type=int,default=350)
    ap.add_argument('--interval',type=int,default=60)
    ap.add_argument('--codex',help='Path to native Codex executable')
    ap.add_argument('--claude',help='Path to Claude CLI executable')
    ap.add_argument('--claude-interval',type=int,default=120)
    ap.add_argument('--claude-once',action='store_true',help='Test direct Claude usage without launching overlay')
    args=ap.parse_args()
    if args.claude_once:
        import json
        try: print(json.dumps(read_usage(args.claude),indent=2)); return 0
        except Exception as exc: print('Claude:',str(exc),file=sys.stderr); return 1
    if os.name!='nt': ap.error('Windows 11 only')
    if not 30<=args.interval<=3600 or not 220<=args.width<=500 or args.offset<0 or not 60<=args.claude_interval<=3600: ap.error('Invalid layout or interval')
    u=ctypes.windll.user32
    try: u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError,OSError): pass
    u.FindWindowW.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR]; u.FindWindowW.restype=wintypes.HWND
    u.GetForegroundWindow.restype=wintypes.HWND
    u.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    k=ctypes.windll.kernel32
    k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]; k.OpenProcess.restype=wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes=[wintypes.HANDLE]
    shell_hosts={'startmenuexperiencehost.exe','searchhost.exe','searchapp.exe','shellexperiencehost.exe','shellhost.exe'}
    def shell_foreground(fg,cls):
        if cls in ('Progman','WorkerW','Shell_TrayWnd','DV2ControlHost'):
            return True
        pid=wintypes.DWORD()
        if not fg or not u.GetWindowThreadProcessId(fg,ctypes.byref(pid)): return False
        handle=k.OpenProcess(0x1000,False,pid.value)
        if not handle: return False
        try:
            buf=ctypes.create_unicode_buffer(1024); size=wintypes.DWORD(len(buf))
            if k.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(size)):
                return os.path.basename(buf.value).lower() in shell_hosts
            return False
        finally: k.CloseHandle(handle)
    u.GetParent.argtypes=[wintypes.HWND]; u.GetParent.restype=wintypes.HWND
    u.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    u.IsWindowVisible.argtypes=[wintypes.HWND]
    u.GetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int]; u.GetWindowLongW.restype=ctypes.c_long
    u.SetWindowLongW.argtypes=[wintypes.HWND,ctypes.c_int,ctypes.c_long]
    u.SetWindowPos.argtypes=[wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.UINT]
    def rect(h):
        r=wintypes.RECT()
        if h and u.GetWindowRect(h,ctypes.byref(r)): return (r.left,r.top,r.right,r.bottom)
    root=tk.Tk(); root.withdraw(); root.overrideredirect(True); root.title('QuotaBar')
    root.attributes('-topmost',True)
    canvas=tk.Canvas(root,highlightthickness=0,bd=0); canvas.pack(fill='both',expand=True)
    stop=threading.Event(); inbox=queue.Queue(); layoutbox=queue.Queue()
    states={'Codex':EMPTY,'Claude':EMPTY}; layout=None; last_safe_layout=None; details=None
    def poll_codex():
        cli=None; ident=0
        try:
            while not stop.is_set():
                try:
                    if args.demo:
                        now=time.time()
                        snap={'windows':{'5h':{'remaining':78,'reset_at':now+9780},'7d':{'remaining':34,'reset_at':now+310860}},'at':now,'state':'demo'}
                    else:
                        if cli is None: cli=Codex(args.codex)
                        ident+=1
                        snap=codex_snapshot(normalize(cli.request(ident,'account/rateLimits/read')),time.time())
                    inbox.put(('Codex',snap))
                except Exception:
                    inbox.put(('Codex',None))
                    if cli:
                        try: cli.close()
                        except Exception: pass
                    cli=None
                stop.wait(args.interval)
        finally:
            if cli:
                try: cli.close()
                except Exception: pass
    def poll_claude():
        delay=args.claude_interval
        while not stop.is_set():
            try:
                if args.demo:
                    now=time.time()
                    snap={'windows':{'5h':{'remaining':62,'reset_at':now+7200},'7d':{'remaining':94,'reset_at':now+86400}},'at':now,'state':'demo'}
                else:
                    snap=read_usage(args.claude)
                inbox.put(('Claude',snap))
                delay=args.claude_interval
            except UnsupportedUsage as exc:
                inbox.put(('Claude',None))
                print('Claude:',exc,flush=True)
                return
            except Exception as exc:
                inbox.put(('Claude',None))
                print('Claude:',type(exc).__name__,str(exc) if isinstance(exc,RuntimeError) else '',flush=True)
                delay=min(1800,max(args.claude_interval,delay*2))
            stop.wait(delay)
    def inspect_layout():
        # Query taskbar accessibility from a background thread, never block Tk.
        from pywinauto import Desktop
        desktop=Desktop(backend='uia')
        while not stop.is_set():
            try:
                hwnd=u.FindWindowW('Shell_TrayWnd',None)
                r=rect(hwnd)
                occupied=[]
                if r:
                    l,t,rr,b=r
                    controls=desktop.window(handle=hwnd).descendants()
                    for c in controls:
                        if c.element_info.control_type not in ('Button','SplitButton','ListItem','TabItem','MenuItem','Hyperlink'): continue
                        z=c.rectangle()
                        if z.right>z.left and z.bottom>z.top and z.bottom>t and z.top<b and z.right-z.left<(rr-l)*.8:
                            occupied.append((z.left,z.right))
                    # Fail closed when no taskbar controls were discovered.
                    gap=choose_gap(l,l+(rr-l)//2,occupied,args.offset,250,args.width) if occupied else None
                    layoutbox.put((r,gap))
            except Exception: layoutbox.put((None,None))
            stop.wait(3)
    threading.Thread(target=poll_codex,daemon=True).start()
    threading.Thread(target=poll_claude,daemon=True).start()
    if not args.manual_layout: threading.Thread(target=inspect_layout,daemon=True).start()
    def exit_app():
        stop.set()
        root.destroy()
    def describe():
        nonlocal details
        if details and details.winfo_exists(): details.lift(); return
        details=tk.Toplevel(root); details.title('QuotaBar — detalhes')
        details.geometry('420x260'); details.resizable(False,False)
        text=tk.Label(details,justify='left',anchor='nw',padx=18,pady=18,font=('Segoe UI',11)); text.pack(fill='both',expand=True)
        def refresh():
            if not details.winfo_exists(): return
            now=time.time(); lines=[]
            for name,s in states.items():
                lines.append(name+' — '+{'ok':'atualizado','stale':'desatualizado','missing':'sem dados','demo':'simulado'}.get(s['state'],s['state']))
                for label in ('5h','7d'):
                    v=value(s,label,now); w=s.get('windows',{}).get(label,{})
                    r=w.get('reset_at')
                    reset=time.strftime('%d/%m %H:%M',time.localtime(r)) if r else '—'
                    lines.append(f'   {label}: {v if v is not None else "—"}% disponível | renova {reset}')
                lines.append('   Última leitura: '+(time.strftime('%d/%m %H:%M',time.localtime(s['at'])) if s.get('at') else '—'))
            text.config(text='\n'.join(lines)); details.after(1000,refresh)
        refresh()
    menu=tk.Menu(root,tearoff=0); menu.add_command(label='Detalhes',command=describe); menu.add_separator(); menu.add_command(label='Sair do QuotaBar',command=exit_app)
    menu_open=False
    def popup(e):
        nonlocal menu_open
        menu_open=True
        try: menu.tk_popup(e.x_root,e.y_root)
        finally:
            menu_open=False
            menu.grab_release()
    canvas.bind('<Button-3>',popup); canvas.bind('<Button-1>',lambda e:describe())
    def draw(w,h):
        now=time.time()
        dark=False
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k: dark=not winreg.QueryValueEx(k,'SystemUsesLightTheme')[0]
        except OSError: pass
        bg='#20252c' if dark else '#e0e9f5'; fg='#f2f4f7' if dark else '#26364b'; dim='#aebdca' if dark else '#64758c'
        canvas.configure(bg=bg); canvas.delete('all')
        sep=w/2
        canvas.create_line(sep,7,sep,h-7,fill='#444f5b' if dark else '#becbdb')
        for i,(name,s) in enumerate(states.items()):
            x=i*w/2; cell=w/2
            stale=s['state'] in ('stale','missing')
            age=now-s['at'] if s.get('at') else None
            if age is not None and age>2*(args.interval if name=='Codex' else args.claude_interval): stale=True
            fontname=('Segoe UI',-max(12,min(18,int(h*.27))),'bold')
            pctfont=('Segoe UI',-max(12,min(17,int(h*.25),int(cell/9))),'bold')
            canvas.create_text(x+cell/2,h*.24,text=name+(' •' if stale else ' · demo' if args.demo else ''),fill=dim if stale else fg,font=fontname)
            for j,label in enumerate(('5h','7d')):
                v=value(s,label,now); center=x+cell*(.25+j*.5)
                color=dim if v is None or stale else '#dc5757' if v<20 else '#be8a12' if v<50 else '#16834d' if not dark else '#6fd3a0'
                canvas.create_text(center,h*.60,text=f'{label} {v if v is not None else "—"}'+('%' if v is not None else ''),fill=color,font=pctfont)
                barw=cell*.39; y=h*.84
                canvas.create_line(center-barw/2,y,center+barw/2,y,fill='#55606c' if dark else '#c2cfdf',width=3)
                if v is not None and v>0: canvas.create_line(center-barw/2,y,center-barw/2+barw*v/100,y,fill=color,width=3)
    last_geom=None
    def position():
        nonlocal layout,last_geom,last_safe_layout
        while not inbox.empty():
            name,s=inbox.get_nowait()
            if s is None: states[name]={**states[name],'state':'stale'}
            else: states[name]=s
        while not layoutbox.empty(): layout=layoutbox.get_nowait()
        now=time.time()
        hwnd=u.FindWindowW('Shell_TrayWnd',None); r=rect(hwnd)
        geom=None
        if r and u.IsWindowVisible(hwnd):
            l,t,rr,b=r; h=b-t
            screen_h=u.GetSystemMetrics(1)
            fg=u.GetForegroundWindow(); fr=rect(fg)
            cls=ctypes.create_unicode_buffer(256); u.GetClassNameW(fg,cls,256)
            shell=shell_foreground(fg,cls.value)
            full=bool(fr and fg!=hwnd and not shell and fr[0]<=l and fr[1]<=0 and fr[2]>=rr and fr[3]>=screen_h)
            if not shell and layout and layout[0]==r and layout[1]: last_safe_layout=layout
            effective_layout=last_safe_layout if shell and last_safe_layout and last_safe_layout[0]==r else layout
            if 28<=h<=140 and abs(b-screen_h)<=4 and not full:
                gap=(l+args.offset,args.width) if args.manual_layout and l+args.offset+args.width<=l+(rr-l)//2 else (effective_layout[1] if effective_layout and effective_layout[0]==r else None)
                if gap: geom=(gap[0],t+3,gap[1],h-6)
        if geom:
            x,y,w,h=geom
            if geom!=last_geom:
                root.geometry(f'{w}x{h}+{x}+{y}'); root.deiconify(); root.update_idletasks()
                wh=u.GetParent(root.winfo_id()) or root.winfo_id()
                style=u.GetWindowLongW(wh,-20)
                u.SetWindowLongW(wh,-20,(style|0x80|0x08000000)&~0x40000)
                u.SetWindowPos(wh,wintypes.HWND(-1),x,y,w,h,0x10|0x40)
                last_geom=geom
            draw(w,h)
        else:
            root.withdraw(); last_geom=None
        if not geom and args.manual_layout is False and layout is not None and layout[1] is None:
            # keep the overlay hidden rather than covering buttons
            pass
    def raise_panel():
        if last_geom is not None and not menu_open and root.winfo_viewable():
            wh=u.GetParent(root.winfo_id()) or root.winfo_id()
            u.SetWindowPos(wh,wintypes.HWND(-1),0,0,0,0,0x01|0x02|0x10)

    # No native WinEvent callback inside Tk's message pump.
    # Tkinter's own timers run on the GUI thread and avoid the GIL
    # re-entry crash observed with ctypes callbacks on Python 3.9.
    def tick():
        if stop.is_set(): return
        position()
        root.after(2000,tick)
    def contingency():
        if stop.is_set(): return
        raise_panel()
        root.after(5000,contingency)
    print('QuotaBar v0.3.1 iniciado. Ctrl+C para encerrar; botao direito no painel para sair.',flush=True)
    if not args.manual_layout: print('Se o painel nao aparecer, confira a area livre e tente --manual-layout.',flush=True)
    root.protocol('WM_DELETE_WINDOW',exit_app)
    # Allow terminating from console or the details window.
    tick(); contingency(); root.mainloop()
if __name__=='__main__': raise SystemExit(main())
