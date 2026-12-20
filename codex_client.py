"""Codex-O-Meter: local account quota to USB serial. Python 3.10+."""
import argparse
import json
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path


def command(override=None):
    binary = override or (shutil.which('codex.cmd') if os.name == 'nt' else None) or shutil.which('codex')
    if not binary:
        raise RuntimeError('Codex CLI nao encontrado. Instale e execute codex login.')
    p = Path(binary)
    if os.name == 'nt' and p.suffix.lower() in ('.cmd', '.bat'):
        js = p.parent / 'node_modules' / '@openai' / 'codex' / 'bin' / 'codex.js'
        node = shutil.which('node.exe') or shutil.which('node')
        if js.is_file() and node:
            return [node, str(js), 'app-server']
        raise RuntimeError('Shim npm nao reconhecido. Use --codex com o caminho do codex.exe nativo.')
    return [str(p), 'app-server']


class Codex:
    def __init__(self, override=None):
        self.q = queue.Queue()
        self.proc = subprocess.Popen(command(override), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace', bufsize=1,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        threading.Thread(target=self.reader, daemon=True).start()
        try:
            self.request(0, 'initialize', {'clientInfo': {'name': 'codexmeter', 'title': 'Codex-O-Meter', 'version': '0.6.1'}})
            self.send({'method': 'initialized', 'params': {}})
        except BaseException:
            self.close()
            raise

    def reader(self):
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
                if isinstance(msg, dict):
                    self.q.put(msg)
            except ValueError:
                continue
        self.q.put(None)

    def send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + '\n')
        self.proc.stdin.flush()

    def request(self, ident, method, params=None):
        msg = {'id': ident, 'method': method}
        if params is not None:
            msg['params'] = params
        self.send(msg)
        end = time.monotonic() + 30
        while True:
            try:
                reply = self.q.get(timeout=max(0, end - time.monotonic()))
            except queue.Empty:
                raise RuntimeError('Tempo limite de resposta do Codex') from None
            if reply is None:
                raise RuntimeError('Codex App Server encerrou')
            if reply.get('method') and 'id' in reply:
                self.send({'id': reply['id'], 'error': {'code': -32601, 'message': 'Method not supported'}})
                continue
            if reply.get('id') != ident:
                continue
            if 'error' in reply:
                raise RuntimeError('Consulta recusada pelo Codex; confira login e versao da CLI.')
            return reply['result']

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def normalize(result, now=None):
    now = time.time() if now is None else now
    buckets = result.get('rateLimitsByLimitId') or {}
    limits = buckets.get('codex') or result.get('rateLimits') or {}
    if limits.get('limitId') not in (None, 'codex'):
        raise RuntimeError('Limite principal do Codex nao encontrado')
    def window(x):
        if not isinstance(x, dict) or not isinstance(x.get('usedPercent'), (int, float)):
            return None
        reset = x.get('resetsAt')
        return {'remaining': round(max(0, min(100, 100-x['usedPercent'])), 1),
                'minutes': x.get('windowDurationMins'),
                'reset': max(0, int(reset-now)) if isinstance(reset, (int, float)) else None}
    primary, secondary = window(limits.get('primary')), window(limits.get('secondary'))
    if primary is None and secondary is None:
        raise RuntimeError('Nenhum limite disponivel; verifique a autenticacao ChatGPT.')
    return {'v': 1, 'status': 'ok', 'primary': primary, 'secondary': secondary, 'interval': 60}



