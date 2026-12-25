# Tasks

## 1. Tokens e fontes do harness

- [x] 1.1 Fontes empacotadas: `web/public/fonts/` com `InterVariable.ttf`, `OpenMono-Regular.ttf`, `OpenMono-Bold.ttf` + licenças (`Inter-LICENSE.txt`, `OpenMono-OFL.txt`) baixadas do repositório `anomalyco/opencode` (assets/fonts do desktop)
- [x] 1.2 `web/src/index.css`: reescrever o bloco de tema com os tokens **oc-2 dark** do `theme.json` (`--oc-*`: bg-base/deep, layers 01–04, text base/muted/faint, accent/accent-text/accent-hover, border/strong, overlay hover/pressed, scrim, estados com bg, radius panel/row, inset-shell, container-session) + mapear as variáveis semânticas HeroUI para os tokens + `@font-face` locais (InterVariable truetype-variations 100–900; OpenMono 400/700, `font-display: swap`) + `@theme` Tailwind (`--font-sans` Inter, `--font-mono` OpenMono) + manter acabamento (scrollbar fina thumb 0.12, `::selection`/`:focus-visible` no acento, reduced-motion, overscroll)
- [x] 1.3 `web/index.html`: manter `class="dark" data-theme="dark"` (sem mudança funcional; verificar)

## 2. Layout tipo harness

- [x] 2.1 `App.tsx`: reescrever o shell — sidebar 240px (marca dot+glow, "Nova conversa" layer-01 radius-row, seção "CONVERSAS" mono uppercase, rows de thread com id mono + data faint, ativa = layer-02 + barra de acento 2px) e topbar 48px (thread id mono + data; switcher segmentado Conversa/Grafo/Execução substituindo Tabs: container layer-01, ativo layer-03 + texto base)
- [x] 2.2 `App.tsx`: timeline de transcript (`mx-auto max-w-[var(--oc-container-session)]`, rótulos mono faint "VOCÊ"/"DARWIN", humano em painel layer-01 radius-panel, IA texto puro leading-relaxed) + `LiveState.parts` ordenado (token → última part de texto; reasoning → part colapsável única; tool start/end → part por `call_id` com chevron, dot de status pulsando/concluído, nome mono, preview expansível `bg-deep`) + estados (Alert erro, Spinner "pensando…", thread vazia com dica) + composer na base (painel layer-01 border-strong radius-panel focus-within accent-text, textarea nativa transparente, dica mono, botão envio 32px accent SVG seta, disabled layer-03)
- [x] 2.3 `GraphView.tsx`: paleta `GRAPH` re-derivada dos tokens oc (edge `#484848`, nó layer-01/stroke border-strong/texto `#dbdbdb`, terminal bg-deep, ativo accent + stroke accent-text + texto branco), legenda mono
- [x] 2.4 `TraceView.tsx`: cards layer-01 radius-panel/border oc, `TypeTag` mono (nó layer-03/muted; tool `#4b4025`/`#f2cf76`; aprovação `#021945`/`#7698fd`), previews `bg-deep` mono, timestamps mono faint
- [x] 2.5 `ApprovalModal.tsx`: alvo mono break-all, preview `bg-deep` mono `#dbdbdb` radius-row (resto via variáveis HeroUI)

## 3. Verificação e docs

- [x] 3.1 `npm run build` + `npm run lint` verdes em `web/`
- [x] 3.2 `uv run pytest -q` verde (backend intocado) + smoke `darwin-web`: GET `/` com tema, fontes servidas em `/fonts/InterVariable.ttf` (200)
- [x] 3.3 README: atualizar parágrafo "Tema" da seção Web (harness OpenCode: tokens oc-2, fontes empacotadas, layout sidebar/timeline/composer)
