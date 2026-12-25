# Proposal

## Why

A UI atual (tema Obsidian) ainda é "pobre" na avaliação do usuário: bolhas de chat genéricas, sem a densidade e o acabamento de um harness de agente de verdade. A referência pedida é o **OpenCode Desktop** (harness instalado na máquina, open source em `anomalyco/opencode`): tema dark quase-preto com acento azul, timeline estilo transcript (não bolhas), parts de ferramenta colapsáveis, composer fixo na base e tipografia própria (**Inter** + **OpenMono**, empacotadas com licença OFL/SIL). Todos os tokens oficiais foram extraídos de `packages/desktop/apps/desktop/assets/theme.json` (tema "oc-2", modo dark) — a base é o design system real, não uma imitação aproximada.

## What Changes

- **Tema OpenCode (oc-2 dark)** substitui o tema Obsidian: fundo `#161616` (bg-base), profundo `#080808`, camadas `#242424`/`#2e2e2e`/`#3a3a3a`/`#5c5c5c`, texto `#fafafa`/muted `#aeaeae`/faint `#808080`, acento **azul `#3b5cf6`** (texto de acento `#a2bcff`), bordas `rgba(255,255,255,0.06/0.12)`, overlays hover/pressed `6%/10%`, scrim `rgba(0,0,0,0.6)`, estados success/warning/danger/info em tons dark do tema. Variáveis HeroUI semânticas + tokens `--oc-*` num bloco único.
- **Tipografia do harness**: `InterVariable.ttf` (UI) e `OpenMono-Regular/Bold.ttf` (mono: ids, tools, previews, meta) empacotadas em `web/public/fonts/` com as licenças (Inter OFL, OpenMono OFL); `@font-face` local (sem CDN) + `@theme` do Tailwind mapeando `font-sans`/`font-mono`.
- **Layout tipo harness** (substitui abas + bolhas): sidebar de conversas (marca, "Nova conversa", lista de threads com ativa destacada em barra de acento); barra superior (thread id mono + data, switcher de painéis segmentado); **timeline de transcript** centralada (`max-w` 744px = `container-session` do tema): mensagens em estilo documento com rótulo mono ("Você"/"Darwin"), durante o turno **parts ordenadas** (raciocínio colapsável, tool rows com status/preview expansível, texto crescendo); composer fixo na base (painel radius 10, textarea transparente, dica de teclado mono, botão de envio no acento).
- **Raios do tema**: `radius-panel: 10`, `radius-row: 6`, `inset-shell: 8` (numerais do `theme.json`).
- GraphView/TraceView/ApprovalModal reaproveitam os mesmos tokens (paleta do grafo, tags por tipo com cores de estado, previews em `bg-deep` mono).
- `web-ui` MODIFIED: requisito "Tema visual dark (Obsidian)" REMOVIDO; ADDED "Tema visual OpenCode (harness desktop)", "Layout tipo harness (conversas, timeline e composer)" e "Tipografia do harness (Inter + OpenMono)". Requisitos funcionais (streaming, aprovação, threads, grafo, trace, painéis, acabamento) inalterados.

## Capabilities

### New Capabilities

(nenhuma)

### Modified Capabilities

- `web-ui`: troca do requisito de tema (Obsidian → OpenCode) + dois requisitos novos (layout harness, tipografia empacotada). "Acabamento visual polido" mantido (scroll contido, scrollbar, seleção/foco no acento, reduced-motion) — agora com o acento azul.

## Impact

- **Código**: `web/` — `src/index.css` (tokens/fontes), `src/App.tsx` (layout reescrito), `src/components/{GraphView,TraceView,ApprovalModal}.tsx` (tokens), `public/fonts/` (novos: 2 TTF + 2 licenças), `index.html` (sem mudança funcional). Backend/API/testes Python inalterados.
- **Dependências**: nenhuma nova npm; fontes locais (~2 MB no repo, licenças incluídas).
- **Acessibilidade**: texto `#fafafa` sobre `#161616` ≈ 17:1; muted `#aeaeae` ≈ 8:1; acento `#a2bcff` para texto/link (o `#3b5cf6` só como fundo de botão com texto branco).
- **Fora de escopo**: theme switcher (dark fixo; tokens prepararam light futuro), ícones via fonte OpenMono-Icons (SVGs inline no lugar), parts históricas de tool na timeline (histórico vem só como mensagens; tools ficam no painel Execução), modo estreito/mobile dedicado.