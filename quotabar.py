"""Codex and Claude quota widget for Windows 10 and 11. Python 3.9+."""
import argparse
import ctypes
from ctypes import wintypes
import os, queue, sys, threading, time
import tkinter as tk
from quota import codex_snapshot,value,choose_gap,reset_countdown
from claude_client import read_usage, UnsupportedUsage
from codex_client import Codex,normalize
from windows_layout import (monitors, select_monitor, clamp, default_position,
                            monitor_at, load_settings, save_settings)

EMPTY={'windows':{},'at':None,'state':'missing'}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--demo',action='store_true')
    mode=ap.add_mutually_exclusive_group()
    mode.add_argument('--widget',action='store_true',help='Movable widget above the taskbar')
    mode.add_argument('--taskbar',action='store_true',help='Overlay the taskbar as in the original version')
    ap.add_argument('--monitor',help='primary, secondary, or display number (1, 2, ...)')
    ap.add_argument('--list-monitors',action='store_true',help='Show display positions and exit')
    ap.add_argument('--manual-layout',action='store_true',help='Fixed position over left taskbar gap; verify no overlap')
    ap.add_argument('--offset',type=int,default=100)
    ap.add_argument('--width',type=int,default=350)
    ap.add_argument('--height',type=int,default=72,help='Widget height in pixels')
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
    if os.name!='nt': ap.error('Windows only')
    if not 30<=args.interval<=3600 or not 220<=args.width<=500 or not 48<=args.height<=160 or args.offset<0 or not 60<=args.claude_interval<=3600: ap.error('Invalid layout or interval')
    u=ctypes.windll.user32
    try: u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError,OSError): pass
    if args.list_monitors:
        for index, monitor in enumerate(monitors(), 1):
            print(f'{index}: {monitor["device"]} {"primary" if monitor["primary"] else "secondary"} '
                  f'display={monitor["display"]} work={monitor["work"]}')
        return 0
    widget_mode=args.widget or (not args.taskbar and sys.getwindowsversion().build < 22000)
    settings=load_settings()
    monitor_selector=args.monitor or (settings.get('monitor', 'secondary') if widget_mode else 'primary')
    try: select_monitor(monitors(), monitor_selector)
    except ValueError as exc: ap.error(str(exc))
    if not widget_mode and monitor_selector!='primary' and not args.manual_layout:
        ap.error('Secondary taskbar placement requires --manual-layout')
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
    widget_positions=settings.get('positions',{}) if isinstance(settings.get('positions'),dict) else {}
    widget_xy=None; widget_monitor=None; last_geom=None
    drag={'start':None,'moved':False}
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
    if not widget_mode and not args.manual_layout: threading.Thread(target=inspect_layout,daemon=True).start()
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
                    countdown=reset_countdown(s,label,now,full=True)
                    lines.append(f'   {label}: {v if v is not None else "—"}% disponível | renova em {countdown or "—"} ({reset})')
                lines.append('   Última leitura: '+(time.strftime('%d/%m %H:%M',time.localtime(s['at'])) if s.get('at') else '—'))
            text.config(text='\n'.join(lines)); details.after(1000,refresh)
        refresh()
    def remember_position(monitor, x, y):
        left,top,_,_=monitor['work']
        widget_positions[monitor['device']]={'x':x-left,'y':y-top}
        settings['positions']=widget_positions
        settings['monitor']=monitor['device']
        save_settings(settings)
    def switch_monitor(selector):
        nonlocal monitor_selector,widget_xy,widget_monitor,last_geom
        monitor_selector=selector
        widget_xy=None; widget_monitor=None; last_geom=None
        settings['monitor']=select_monitor(monitors(),selector)['device']
        save_settings(settings)
        position()
    def reset_position():
        nonlocal widget_xy,widget_monitor,last_geom
        monitor=select_monitor(monitors(),monitor_selector)
        widget_positions.pop(monitor['device'],None)
        widget_xy=None; widget_monitor=None; last_geom=None
        settings['positions']=widget_positions
        save_settings(settings)
        position()
    menu=tk.Menu(root,tearoff=0); menu.add_command(label='Detalhes',command=describe)
    if widget_mode:
        menu.add_command(label='Mover para tela principal',command=lambda:switch_monitor('primary'))
        menu.add_command(label='Mover para tela secundaria',command=lambda:switch_monitor('secondary'))
        menu.add_command(label='Repor posicao',command=reset_position)
    menu.add_separator(); menu.add_command(label='Sair do QuotaBar',command=exit_app)
    menu_open=False
    def popup(e):
        nonlocal menu_open
        menu_open=True
        try: menu.tk_popup(e.x_root,e.y_root)
        finally:
            menu_open=False
            menu.grab_release()
    def press(e):
        drag['start']=(e.x_root,e.y_root,widget_xy)
        drag['moved']=False
    def move(e):
        nonlocal widget_xy,last_geom
        if not drag['start'] or drag['start'][2] is None: return
        px,py,origin=drag['start']
        dx,dy=e.x_root-px,e.y_root-py
        if not drag['moved'] and abs(dx)+abs(dy)<4: return
        drag['moved']=True
        widget_xy=(origin[0]+dx,origin[1]+dy)
        show_at((*widget_xy,args.width,args.height))
    def release(e):
        nonlocal monitor_selector,widget_xy,widget_monitor,last_geom
        if not drag['start']: return
        drag['start']=None
        if not drag['moved']:
            describe(); return
        screens=monitors()
        chosen=monitor_at(screens,widget_xy[0]+args.width//2,widget_xy[1]+args.height//2)
        if chosen is None: chosen=select_monitor(screens,monitor_selector)
        widget_xy=clamp(*widget_xy,args.width,args.height,chosen['work'])
        widget_monitor=chosen['device']; monitor_selector=chosen['device']
        remember_position(chosen,*widget_xy)
        last_geom=None
        position()
    canvas.bind('<Button-3>',popup)
    if widget_mode:
        canvas.bind('<ButtonPress-1>',press)
        canvas.bind('<B1-Motion>',move)
        canvas.bind('<ButtonRelease-1>',release)
    else: canvas.bind('<Button-1>',lambda e:describe())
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
            canvas.create_text(x+cell/2,h*.18,text=name+(' •' if stale else ' · demo' if args.demo else ''),fill=dim if stale else fg,font=fontname)
            for j,label in enumerate(('5h','7d')):
                v=value(s,label,now); center=x+cell*(.25+j*.5)
                color=dim if v is None or stale else '#dc5757' if v<20 else '#be8a12' if v<50 else '#16834d' if not dark else '#6fd3a0'
                canvas.create_text(center,h*.47,text=f'{label} {v if v is not None else "—"}'+('%' if v is not None else ''),fill=color,font=pctfont)
                countdown=reset_countdown(s,label,now)
                timerfont=('Segoe UI',-max(10,min(13,int(h*.17),int(cell/14))))
                canvas.create_text(center,h*.70,text=f'em {countdown}' if countdown else 'renova —',fill=dim if stale else fg,font=timerfont)
                barw=cell*.39; y=h*.90
                canvas.create_line(center-barw/2,y,center+barw/2,y,fill='#55606c' if dark else '#c2cfdf',width=3)
                if v is not None and v>0: canvas.create_line(center-barw/2,y,center-barw/2+barw*v/100,y,fill=color,width=3)
    def show_at(geom):
        nonlocal last_geom
        x,y,w,h=geom
        if geom!=last_geom:
            if last_geom is None or last_geom[2:]!=(w,h):
                # Tk geometry cannot represent negative virtual-desktop X correctly.
                root.geometry(f'{w}x{h}+0+0')
            root.deiconify(); root.update_idletasks()
            wh=u.GetParent(root.winfo_id()) or root.winfo_id()
            style=u.GetWindowLongW(wh,-20)
            u.SetWindowLongW(wh,-20,(style|0x80|0x08000000)&~0x40000)
            u.SetWindowPos(wh,wintypes.HWND(-1),x,y,w,h,0x10|0x40)
            last_geom=geom
        draw(w,h)
    def position():
        nonlocal layout,last_geom,last_safe_layout,widget_xy,widget_monitor
        while not inbox.empty():
            name,s=inbox.get_nowait()
            if s is None: states[name]={**states[name],'state':'stale'}
            else: states[name]=s
        while not layoutbox.empty(): layout=layoutbox.get_nowait()
        if widget_mode:
            screen=select_monitor(monitors(),monitor_selector)
            if widget_monitor!=screen['device'] or widget_xy is None:
                stored=widget_positions.get(screen['device'])
                work=screen['work']
                if isinstance(stored,dict) and type(stored.get('x')) is int and type(stored.get('y')) is int:
                    widget_xy=clamp(work[0]+stored['x'],work[1]+stored['y'],args.width,args.height,work)
                else:
                    widget_xy=default_position(args.width,args.height,work)
                widget_monitor=screen['device']
            if not drag['moved'] or drag['start'] is None:
                widget_xy=clamp(*widget_xy,args.width,args.height,screen['work'])
            show_at((*widget_xy,args.width,args.height))
            return
        now=time.time()
        screen=select_monitor(monitors(),monitor_selector)
        taskbar_class='Shell_TrayWnd' if screen['primary'] else 'Shell_SecondaryTrayWnd'
        hwnd=u.FindWindowW(taskbar_class,None); r=rect(hwnd)
        geom=None
        if r and u.IsWindowVisible(hwnd):
            l,t,rr,b=r; h=b-t
            screen_left,screen_top,screen_right,screen_bottom=screen['display']
            fg=u.GetForegroundWindow(); fr=rect(fg)
            cls=ctypes.create_unicode_buffer(256); u.GetClassNameW(fg,cls,256)
            shell=shell_foreground(fg,cls.value)
            full=bool(fr and fg!=hwnd and not shell and fr[0]<=screen_left and fr[1]<=screen_top and fr[2]>=screen_right and fr[3]>=screen_bottom)
            if not shell and layout and layout[0]==r and layout[1]: last_safe_layout=layout
            effective_layout=last_safe_layout if shell and last_safe_layout and last_safe_layout[0]==r else layout
            if 28<=h<=140 and abs(b-screen_bottom)<=4 and not full:
                gap=(l+args.offset,args.width) if args.manual_layout and l+args.offset+args.width<=l+(rr-l)//2 else (effective_layout[1] if effective_layout and effective_layout[0]==r else None)
                if gap: geom=(gap[0],t+3,gap[1],h-6)
        if geom:
            x,y,w,h=geom
            show_at((x,y,w,h))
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
    print('QuotaBar v0.4.1 iniciado. Botao direito no painel para mover ou sair.',flush=True)
    if not widget_mode and not args.manual_layout: print('Se o painel nao aparecer, confira a area livre e tente --manual-layout.',flush=True)
    root.protocol('WM_DELETE_WINDOW',exit_app)
    # Allow terminating from console or the details window.
    tick(); contingency(); root.mainloop()
if __name__=='__main__': raise SystemExit(main())
