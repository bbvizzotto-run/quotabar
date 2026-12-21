# QuotaBar — Codex + Claude
Versão 0.4.1 para Windows 10 e 11. Monitor de limites de uso disponíveis (não quantidade absoluta de tokens). Cada limite de 5 horas e 7 dias mostra também uma contagem regressiva até a renovação. No Windows 10, abre como widget arrastável na tela secundária, acima da barra de tarefas. A posição é salva por monitor em `%LOCALAPPDATA%\QuotaBar\settings.json`. Se houver só uma tela, usa a principal. No Windows 11, o modo de sobreposição na barra original continua disponível.

## Widget no Windows 10

Execute `iniciar.bat` ou, no PowerShell, `python quotabar.py`. O widget abre na tela secundária. Arraste com o botão esquerdo para ajustar a posição. Um clique abre os detalhes. O botão direito oferece opções para trocar de tela, repor a posição e sair. Para testar a interface com dados fictícios, execute `demo.bat`.

Opções de posição:

```powershell
python quotabar.py --list-monitors
python quotabar.py --widget --monitor primary
python quotabar.py --widget --monitor secondary --width 400 --height 80
python quotabar.py --taskbar --monitor secondary --manual-layout --offset 80 --width 350
```

No modo de barra, `--offset` mede a distância em pixels físicos desde a borda esquerda da barra selecionada. A sobreposição é mostrada apenas quando há espaço na metade esquerda. Na tela secundária, selecione o modo manual. O widget é a opção recomendada para o Windows 10 porque pode ser movido livremente sem cobrir os botões da barra.

## Ajustes da versão 0.3.1
- Independente do Claudiômetro: consulta `claude -p "/usage" --output-format json --no-session-persistence` a cada 120 segundos.
- Codex mantém consulta ao App Server a cada 60 segundos.
- Verifica se a resposta do Claude registra `local_command: usage`, zero turnos, zero tokens, zero duração de API e zero custo. Suspende as consultas ao detectar formato não confirmado ou inferência. Em falhas transitórias, aumenta o intervalo até 30 minutos.
- Interpreta porcentagens disponíveis e renovação no fuso informado pelo CLI. Dados vencidos não são exibidos como atuais.
- Remove callbacks WinEventHook devido a crash nativo PyEval_RestoreThread (GIL) observado no Python 3.9/Windows. Usa apenas timers do Tkinter na thread da interface, verificação de posição a cada 2 s e restauração da sobreposição a cada 5 s. A interface continua sendo uma sobreposição e o Explorer pode ocultá-la durante a abertura do menu Iniciar.
- O modo de consulta não usa credenciais diretamente nem inicia sessão interativa.

## Instalação
Requer Python 3.9+ com Tkinter, Codex CLI e Claude Code autenticados nas respectivas assinaturas. Não requer os monitores do ESP32. Pode coexistir com os dois projetos e com os ESPs. Abra PowerShell na pasta extraída:
```powershell
python -m pip install -r requirements.txt
python quotabar.py --demo --widget --monitor secondary
```
Os valores de demonstração são identificados e fictícios. Se o widget estiver em um lugar inconveniente, arraste-o ou use o menu de contexto. Para o modo de barra, ajuste `--offset` e `--width` em pixels físicos.

## Uso real
Antes de abrir o painel, teste a consulta Claude diretamente:
```powershell
python quotabar.py --claude-once
```
```powershell
python quotabar.py
```
No Windows 11, o modo automático da barra tenta identificar controles acessíveis pelo UI Automation, procurando um vão sem colisões na metade esquerda. Se não encontrar, oculta o painel. Para usar o modo manual:
```powershell
python quotabar.py --taskbar --manual-layout --offset 100 --width 350
```
O modo manual não verifica sobreposição de ícones, portanto ajuste após mudanças no tamanho da tela ou configuração da barra. Clique com botão esquerdo para detalhes/renovação; direito para sair. A sobreposição é ocultada quando detecta tela cheia no monitor escolhido. Barras laterais e auto-ocultação podem exigir ajustes. Não é necessário regravar ESP32 nem conectar USB. Após validar, pode criar um atalho para pythonw.exe com caminho absoluto do quotabar.py e argumentos desejados, na pasta shell:startup, para iniciar ao entrar no Windows; não instala inicialização automática sozinho.

## Fonte dos dados
Codex: protocolo do Codex App Server local autenticado, baseado no Codex-O-Meter v0.6.1 (https://github.com/bbvizzotto-run/codex-o-meter). Consulta account/rateLimits/read; nenhum prompt. O intervalo padrão é 60 segundos. --codex permite informar o executável nativo.
Claude: consulta direta ao comando local /usage da CLI. O teste do usuário confirmou zero turnos, tokens e custo para a versão 2.1.347. Não há garantia de que versões futuras mantenham o mesmo comportamento ou que o resultado seja sempre atualizado pelo servidor, por isso a resposta é validada e o programa pausa a consulta ao detectar inferência ou resposta não confirmada. Uma primeira chamada incompatível ainda pode consumir cota. A interpretação aceita o formato inglês observado, com data e fuso IANA; outros formatos são rejeitados. O intervalo padrão é 120 segundos e pode ser alterado por --claude-interval (mínimo 60). --claude permite indicar o executável. O comando executa a partir de uma pasta temporária para evitar configurações de projeto; hooks globais podem ser executados pelo CLI. Dados anteriores são marcados como desatualizados em caso de falha e ocultados quando a janela vence.

Nenhuma chave, cookie, senha ou conversa é coletada. Não envia prompts deliberados ao modelo.

## Solução de problemas
Se houver qualquer crash nativo persistente no modo automático, teste `python quotabar.py --manual-layout --offset 100 --width 350`, que também evita a biblioteca de acessibilidade UI Automation. Confira se o espaço está livre.

## Testes
```powershell
python -m unittest discover -s tests -v
```
Os testes locais cobrem normalização, expiração, escolha do vão, posicionamento em múltiplas telas, retorno /usage e as verificações de segurança da consulta. A interface é testada no Windows 10 com duas telas. As contas reais exigem Codex CLI e Claude Code autenticados.

## Licença
MIT. O módulo codex_client.py deriva de código de Bruno B. Vizzotto, do projeto Codex-O-Meter, sob MIT.
