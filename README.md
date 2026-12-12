# Nin Hub Overlay

Overlay para o **Nin Online**, do [Nin Hub](https://nin-trade.pages.dev). Ele fica por cima do jogo e faz três coisas:

- **Bosses:** avista o boss pela tela, conta o respawn por mapa, avisa quando ele nasce e sincroniza a lista com os amigos por um **grupo privado**, sem conta.
- **Mapa-múndi:** com o mapa aberto, mostra minérios, monstros (e quantos nascem), peixes com a chance de cada um, drops, e uma busca por mobs, itens, minérios e mapas — tudo com os dados do site.
- **Lojas:** lê a loja de um jogador aberta no jogo e registra no site, com a sua conta (opcional, dá para desligar nas configurações).

> Antes se chamava *Nin Boss Timer*. A configuração e os timers da versão antiga são levados para a pasta nova automaticamente.

> Projeto de fã, não oficial. Não tem relação com os criadores do Nin Online.

## Baixar

**[Baixar a última versão (NinHubOverlay.exe)](https://github.com/Salilo/nin-hub-overlay/releases/latest/download/NinHubOverlay.exe)** · [todas as versões](https://github.com/Salilo/nin-hub-overlay/releases)

1. É um arquivo só: salve o `NinHubOverlay.exe` onde quiser (não precisa instalar nem extrair).
2. Abra o `NinHubOverlay.exe` com o jogo aberto e visível (janela ou tela cheia sem borda). A primeira abertura demora alguns segundos (ele se descompacta sozinho).
3. Windows 10/11 64 bits. Não precisa instalar Python.

O Windows ou o antivírus pode avisar sobre um programa novo, porque o executável não é assinado. O código-fonte está aqui para conferência.

## Mapa-múndi

Abra o mapa-múndi do jogo e o overlay aparece junto, sem você ligar nada. Ele reconhece o mapa pela imagem da tela (os botões verdes + − do canto) e esconde tudo quando você fecha o mapa.

- **Painel do mapa selecionado:** na zona preta do painel do jogo, inimigos com a quantidade que nasce, minérios, e peixes com a chance média de cada um, coloridos pela raridade.
- **No próprio mapa:** ícones de minério e selos de monstros nos mapas, que acompanham o arrasto e a inércia do mapa. Funciona mesmo em mapas que você ainda não visitou: o programa traz o layout do mundo pronto (`data/layout-mundo.json`).
- **Busca** embaixo da busca do jogo: mobs, itens, minérios e mapas, com onde nascem, drops e quem dropa.
- **⚙ Configurações** (ao lado do X do jogo): tecla do mapa, velocidade, opacidade, tamanho dos ícones, a conta do site e toda a configuração dos bosses; **⟳** recarrega o que está na tela.
- Continua **só lendo a imagem**: não injeta nada nem lê a memória do jogo. A única coisa que o programa faz com o mouse é ler a posição dele.

## Como funciona (bosses)

- **Só lê a imagem da janela do jogo** (captura de tela). Não injeta nada, não lê a memória do jogo e não manda tecla nem clique para ele.
- **Nome do mapa:** OCR do Windows (já vem no sistema) no canto inferior esquerdo.
- **Boss:** lê o painel de vida do boss no topo da tela (nome e barra). Ao selecionar um boss, ele entra na lista como *avistado*.
- **Timer:** começa quando a barra chega ao ponto definido para a vida do boss (boss fraco: no primeiro dano; forte: mais perto da morte). O respawn vem dos dados do cliente do jogo.
- Cada boss da lista tem **▶ / II** (iniciar, pausar) e **✕** (tirar). Boss avistado fica na lista até morrer, você iniciar à mão ou tirar.
- **+ Chefe** abre a lista com o rosto de cada boss para adicionar à mão.
- **Segure Shift** com o mouse sobre um boss (na lista de timers ou em + Chefe) para ver todos os drops dele com a % de chance, iguais aos do site.
- **Segure Shift sobre um item do jogo** (o tooltip do item aberto na tela): o programa lê o nome por OCR, acha o item no site (nome em inglês ou português) e mostra descrição, atributos, preço e todos os mobs que dropam, com a foto de cada mob e a %.
- **Bandeja do relógio:** o programa fica com um ícone ao lado do relógio do Windows. Clique no ícone para mostrar/esconder; botão direito: Configurações e **Sair do programa**. O **✕** da janelinha só esconde na bandeja (o programa e os timers continuam rodando).
- **Insert** mostra/esconde a janelinha (a tecla é configurável no ⚙; também dá para abrir já escondido).
- **⚙ Configurações:** tamanho do programa, transparência, sempre por cima, tecla dos drops/itens (Shift, Ctrl, Alt ou desligado), idioma da descrição, som, aviso de "quase" e os pontos do gatilho do timer.

## Grupo privado (sem conta)

- **Criar grupo** gera um código aleatório (12 caracteres + hora de criação). Quem tem o código (ou o link) vê e edita a lista; ninguém mais.
- **O grupo expira 24 horas depois de criado:** o programa e o site param de enviar/receber e o grupo some da lista. A hora vai dentro do código, então não há servidor guardando nada.
- **Copiar código** / **Copiar link** para mandar aos amigos. No site: <https://nin-trade.pages.dev/#/boss-party>
- Quem não tem o programa pode abrir o link no navegador: a página mostra os timers e **apita quando o boss nasce** (deixe a aba aberta).
- Não publique o código em lugar aberto. Quem tiver o código pode alterar a lista.
- A sincronização usa o Supabase Realtime (Broadcast); os timers não ficam guardados em servidor.

## Ajustes

Arquivo `config.json` em `%APPDATA%\NinHubOverlay` (versão `.exe`) ou na pasta do projeto (código-fonte):

| Chave | O que faz |
|---|---|
| `trigger_points` | `[vida máxima do boss, % da barra em que o timer começa]`, com interpolação entre os pontos |
| `map_roi`, `boss_roi` | onde ficam o nome do mapa e o painel do boss (frações da janela) |
| `bar_full_frac` | largura da barra cheia / largura da janela |
| `opacity`, `sound`, `ui_scale`, `topmost` | transparência, som, tamanho e sempre por cima (também no ⚙) |
| `drops_key`, `item_key` | tecla dos drops do boss e da info do item: `shift`, `ctrl`, `alt` ou `off` |

`bosstimer.log` (mesma pasta) registra o que o programa viu: mapa, painel que apareceu/sumiu, gatilho e morte. Ajuda a diagnosticar problemas.

Se o jogo estiver com outra interface/escala e o programa não ler o mapa ou o boss, rode `NinHubOverlay.exe --selftest` (confere o OCR) ou `python -m bosstimer.app --calibrate` (código-fonte), que salva recortes em `debug/`.

## Limites conhecidos

- Só avista o boss que está **selecionado** (painel de vida na tela). Fora disso, use **+ Chefe**.
- Se você perder o alvo antes de a barra chegar ao ponto do gatilho, o timer não começa sozinho: use **▶**.
- O timer começa um pouco **antes** da morte real (no ponto do gatilho).
- Os dados do mapa-múndi (minérios, mobs, peixes, itens) vêm do site e ficam em cache por 24 h. A lista de bosses vem do cliente do jogo e os drops vêm do site, ambos numa data fixa (`data/bosses.json`, `data/drops.json`); bosses e drops novos podem faltar até sair uma versão nova.

## Rodar pelo código

```
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m bosstimer.app
```

Gerar o executável: `build_onefile.bat` (um `.exe` só, em `dist\NinHubOverlay.exe`) ou `build_exe.bat` (pasta) — precisa do PyInstaller: `pip install pyinstaller`.

## Licença

MIT. Os dados dos bosses e as imagens dos rostos vêm do cliente do Nin Online e pertencem aos seus donos.
