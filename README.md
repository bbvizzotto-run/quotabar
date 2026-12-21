# QuotaBar: Codex + Claude

Versão 0.5.0 para Windows 10 e 11. Pequeno widget sempre visível com o **percentual restante** dos limites de 5 horas e 7 dias do Codex e do Claude, cada um com uma contagem regressiva até a renovação.

```
Codex   5h ▓▓▓░░  54%  4h10m │ 7d ▓▓▓▓░  78%  5d08h
Claude  5h ▓▓▓▓▓  95%  4h48m │ 7d ▓▓▓▓▓  98%  5d15h
```

Os planos de assinatura (ChatGPT/Claude) informam só o percentual usado de cada janela. Não existe um número absoluto de tokens restantes para exibir.

## Uso
```powershell
python -m pip install -r requirements.txt
iniciar.bat            # abre sem janela de console (pythonw)
demo.bat               # valores fictícios, sem consultar nada
python quotabar.py --claude-once   # testa a leitura do Claude no terminal
```

- **Arrastar** move o widget, e a posição fica salva por monitor em `%LOCALAPPDATA%\QuotaBar\settings.json`.
- **Clique** abre os detalhes: horário da renovação, limites extras (por exemplo, semanal do Sonnet), última leitura e erros.
- **Botão direito** abre o menu: atualizar agora, trocar de tela, repor posição e sair.
- Cores: verde ≥ 40%, amarelo < 40% e vermelho < 15%. O "⚠" ao lado do nome indica erro de leitura (veja nos detalhes). Valores com mais de 3 intervalos sem atualizar ficam esmaecidos.

Opções: `--monitor primary|secondary|N`, `--width`, `--height` (em escala 100%, o widget ajusta ao DPI da tela), `--interval` (Codex, padrão 60 s), `--claude-interval` (padrão 120 s, mínimo 60), `--codex` e `--claude` (caminhos dos executáveis), `--list-monitors`.

Para iniciar com o Windows, crie em `shell:startup` um atalho para `pythonw.exe "D:\caminho\quotabar.py"`.

## Fonte dos dados
- **Codex:** consulta `account/rateLimits/read` no Codex App Server local (código derivado do Codex-O-Meter). Não envia prompt.
- **Claude:** executa `claude -p /usage --output-format json --no-session-persistence` numa pasta temporária, sem janela. O CLI responde ao `/usage` localmente, com zero turnos, tokens e custo. Toda resposta é verificada e, se algum dia indicar inferência ou custo, o widget suspende as consultas do Claude e mostra "⚠". Falhas transitórias são repetidas com intervalo crescente (até 15 min), mantendo os últimos valores na tela.

Nenhuma chave, cookie ou conversa é lida ou armazenada pelo QuotaBar.

## Testes
```powershell
python -m unittest discover -s tests -v
```

## Licença
MIT. O módulo `codex_client.py` deriva do Codex-O-Meter de Bruno B. Vizzotto, sob MIT.
