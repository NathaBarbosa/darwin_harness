# Design

## Contexto

Referência: **OpenCode Desktop** (harness Tauri/Rust, `anomalyco/opencode`, instalado em `%LOCALAPPDATA%\Programs\ai.opencode.desktop`). O design system oficial foi extraído da fonte:

- `packages/desktop/apps/desktop/assets/theme.json` — tema default "oc-2" (OpenCode): paleta completa (grey-50…1200, red/orange/yellow/green/cyan/blue/purple/pink 100…1200), tokens semânticos light/dark e numerais (`radius-panel: 10`, `radius-row: 6`, `inset-shell: 8`, `container-session: 744`).
- `packages/desktop/apps/desktop/assets/fonts/` — **InterVariable.ttf** (UI), **OpenMono-Regular/Bold.ttf** (mono), **OpenMono-Icons.ttf** (ícone; não usado), licenças OFL/SIL.
- `packages/desktop/ARCHITECTURE.md` — vocabulário de layout: sidebar de projetos/sessões, timeline de sessão virtualizada, composer (attachments/slash/mentions/pickers), painéis laterais/inferiores, dialogs (Normal 480×368).

O Darwin web mantém stack atual (React 19 + Vite + Tailwind v4 + HeroUI v3) e **adota o design system do harness** como base visual/estrutural.

## Decisões

### D1 — Tokens extraídos, não aproximados

Bloco único `:root, .dark, [data-theme="dark"]` em `web/src/index.css` com os tokens **dark** do tema oc-2 (valores do `theme.json`, alpha convertidos):

| Token oc | Valor (dark) | Origem theme.json |
| --- | --- | --- |
| `--oc-bg-base` | `#161616` | background-bg-base = grey-1100 |
| `--oc-bg-deep` | `#080808` | background-bg-deep = grey-1200 |
| `--oc-layer-01..04` | `#242424` `#2e2e2e` `#3a3a3a` `#5c5c5c` | grey-1000/900/800/700 |
| `--oc-text-base` | `#fafafa` | text-text-base = grey-100 |
| `--oc-text-muted` / `--oc-text-faint` | `#aeaeae` / `#808080` | grey-500 / grey-600 |
| `--oc-accent` | `#3b5cf6` | background-bg-accent = blue-600 |
| `--oc-accent-text` / `--oc-accent-hover` | `#a2bcff` / `#7698fd` | text/icon accent dark = blue-400/500 |
| `--oc-border` / `--oc-border-strong` | `rgba(255,255,255,0.06)` / `0.12` | border-base = alpha-light-10, strong = alpha-light-20 |
| `--oc-overlay-hover` / `-pressed` | `rgba(255,255,255,0.06)` / `0.10` | overlay-simple dark |
| `--oc-scrim` | `rgba(0,0,0,0.6)` | overlay-simple-overlay-scrim = alpha-dark-60 |
| `--oc-success/warning/danger/info` (+bg) | `#6bd586`/`#14361d`, `#f2cf76`/`#4b4025`, `#f17471`/`#461516`, `#7698fd`/`#021945` | state-fg/bg dark (green/yellow/red/blue 500/1200) |
| `--oc-radius-panel` / `--oc-radius-row` / `--oc-inset-shell` | `10px` / `6px` / `8px` | numbers do theme.json |
| `--oc-container-session` | `744px` | numbers.container-session |

As variáveis **semânticas do HeroUI** (`--background`, `--accent`, `--field-*`, `--danger`…) apontam para os tokens oc (Modal/Alert/Spinner/ Button herdam o tema). `color-scheme: dark`.

### D2 — Fontes do harness empacotadas

`web/public/fonts/`: `InterVariable.ttf` (peso 100–900, `format("truetype-variations")`), `OpenMono-Regular/Bold.ttf`, + licenças (`Inter-LICENSE.txt`, `OpenMono-OFL.txt`). `@font-face` locais (`font-display: swap`, sem CDN/rede) e `@theme { --font-sans: "InterVariable", …; --font-mono: "OpenMono", … }` para os utilitários `font-sans`/`font-mono`. Mono fica responsável por: ids de thread, nomes de tool, previews, timestamps, dicas de teclado, rótulos de timeline.

### D3 — Layout: sidebar + topbar + timeline + composer

Estrutura (fiel ao harness, adaptada ao chat web):

```
┌─────────────┬──────────────────────────────────────────────┐
│ SIDEBAR 240 │ TOPBAR 48px: id mono + data · switcher      │
│ marca+glow  ├──────────────────────────────────────────────┤
│ + Nova      │  TIMELINE (max-w 744, centralizada)         │
│ CONVERSAS   │   Você: painel layer-01 · Darwin: transcript│
│ threads     │   live: parts ordenadas (reasoning/tool/    │
│ (ativa:     │         texto) · spinner quandobusy         │
│ layer-02 +  ├──────────────────────────────────────────────┤
│ barra azul) │  COMPOSER: painel radius-10 + hint + enviar │
└─────────────┴──────────────────────────────────────────────┘
```

- **Sidebar**: marca (dot azul + glow) + "Darwin"; botão "Nova conversa" (layer-01, radius-row, hover overlay); seção "CONVERSAS" (mono, uppercase, faint); rows de thread (id mono + data faint; ativa = layer-02 + barra de acento 2px + texto base; hover overlay-hover).
- **Topbar**: thread ativa (id mono truncated + data faint) à esquerda; switcher segmentado (Conversa/Grafo/Execução) à direita — container layer-01 radius-row, ativo layer-03 + texto base, inativo muted + hover. Substitui as `Tabs` do HeroUI ("abas ou componente equivalente" — o requisito web-ui já admite equivalente).
- **Timeline**: estilo documento (sem bolhas), `mx-auto max-w-[var(--oc-container-session)]`; cada turno com rótulo mono faint ("VOCÊ"/"DARWIN"); mensagem humana em painel layer-01 radius-panel; assistente em texto puro `text-base` leading-relaxed.
- **Parts ao vivo** (`LiveState.parts` ordenado): `reasoning` → linha colapsável (details, mono faint, texto muted); `tool` → **tool row** (botão: chevron + dot de status (pulsando azul quando rodando, verde quando concluído) + nome mono + status faint; expansível → preview em `bg-deep` radius-row mono `#dbdbdb`); `text` → bloco de texto crescente. Tokens acumulam na última part de texto; tool start/end casa por `call_id`. No `done`, o conteúdo de texto vira a mensagem histórica (API guarda só mensagens).
- **Composer**: container layer-01 border-strong radius-panel (focus-within: border accent-text), textarea nativa transparente (sem HeroUI TextArea), rodapé interno: dica mono faint ("Enter envia · Shift+Enter quebra linha") + botão envio 32px radius-row accent (SVG seta ↑, branco; disabled = layer-03 + faint).
- **Estados**: erro → HeroUI Alert (danger via variáveis); ocupado → Spinner + "pensando…" faint; thread vazia → bloco centralizado com dica (inclui exemplo de pesquisa a fundo).

### D4 — Painéis laterais seguem os tokens

- **GraphView**: paleta `GRAPH` re-derivada — edge `#484848`, nó layer-01 + stroke border-strong, texto `#dbdbdb`, terminal bg-deep, ativo accent `#3b5cf6` + stroke `#a2bcff` + texto branco; legenda mono faint.
- **TraceView**: cards layer-01 radius-panel border oc-border; `TypeTag` mono 10px — nó: layer-03/muted; tool: `#4b4025`/`#f2cf76` (warning dark); aprovação: `#021945`/`#7698fd` (info dark); previews `bg-deep` mono.
- **ApprovalModal**: HeroUI Modal (herda variáveis); preview `bg-deep` mono `#dbdbdb`; alvo em mono break-all.

### D5 — HeroUI mantido onde agrega

Modal (aprovação), Alert (erro) e Spinner continuam HeroUI (acessibilidade/React Aria) tematizados pelas variáveis; Tabs/TextArea saem (switcher e composer próprios, mais fiéis ao harness). Nenhum Provider (v3 é CSS-driven); dark fixo por `class="dark" data-theme="dark"` no `<html>` (já existente).

### D6 — Acabamento herdado

Mantém-se o requisito "Acabamento visual polido": `overscroll-contain` nos roláveis, scrollbar fina (thumb `rgba(255,255,255,0.12)`), `::selection` e `:focus-visible` no acento, `prefers-reduced-motion`. `overscroll-contain` replicado nos novos contêineres.

## Riscos

- **Fontes no repo** (~2 MB): aceitável para app local; licenças OFL incluídas; sem rede em runtime.
- **Fidelidade x adaptação**: o harness é nativo (GPU); a web adaptation usa o mesmo sistema tokens/radius/tipografia/estrutura, não pixels idênticos — degradação aceita e documentada.
- **Parts históricas**: o histórico da API só traz mensagens (tools ficam no painel Execução) — a timeline ao vivo tem parts, o histórico não (documentado no proposal).