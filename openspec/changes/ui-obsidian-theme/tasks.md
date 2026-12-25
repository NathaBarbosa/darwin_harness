# Tasks

## 1. Fundação do tema

- [x] 1.1 `web/src/index.css`: bloco único `:root, .dark, [data-theme="dark"]` após os `@import` com as variáveis semânticas HeroUI sobrescritas (background/surface/overlay/default/muted/accent/focus/link/field/border/separator/status/scrollbar/shadows) + tokens `--darwin-*` (sidebar, superfícies 1-2, bordas, texto, muted, acento/strong, bolha usuário bg/fg) conforme paleta D2; `color-scheme: dark`; `html, body { background: var(--darwin-bg) }`
- [x] 1.2 `web/index.html`: `class="dark" data-theme="dark"` no `<html>` e `bg-background text-foreground` no `<body>`

## 2. Componentes tematizados

- [x] 2.1 `App.tsx`: sidebar (marca com ponto de acento + glow, thread ativa `--darwin-surface-2`, hover com `transition-colors`, separadores `border-white/10`), bolhas (`rounded-2xl` + canto de cauda; usuário `--darwin-user-bg/fg`, IA `--darwin-surface`), textos auxiliares `--darwin-muted`
- [x] 2.2 `GraphView.tsx`: constante de paleta `GRAPH` espelhando os tokens (edge/nó/texto/terminal/ativo), nó ativo com fill de acento + stroke strong, terminais em pílula, legenda de aresta condicional
- [x] 2.3 `TraceView.tsx`: `TypeTag` com tons por tipo (nó/tool/aprovação), cards `rounded-xl` + borda `--darwin-border`, previews `bg-black/25`
- [x] 2.4 `ApprovalModal.tsx`: preview `bg-black/25` + texto `#c9c9c9` (resto herda do tema via HeroUI)

## 3. Acabamento (polish)

- [x] 3.1 `index.css`: scrollbar fina (`scrollbar-width: thin` + `::-webkit-scrollbar` thumb `rgba(255,255,255,0.14)`/trilha transparente), `::selection` com acento 30%, `:focus-visible` anel `2px solid var(--accent)` + offset, `-webkit-font-smoothing: antialiased`, `@media (prefers-reduced-motion: reduce)` desligando transições/animações
- [x] 3.2 `overscroll-contain` nos containers roláveis: lista de mensagens, grafo, trace e `<pre>` do modal (App.tsx, GraphView.tsx, TraceView.tsx wrapper, ApprovalModal.tsx)
- [x] 3.3 Remover `web/src/App.css` (template Vite, sem importação)

## 4. Verificação e docs

- [x] 4.1 `npm run build` (tsc -b + vite) e `npm run lint` (oxlint) verdes em `web/`
- [x] 4.2 `uv run pytest -q` verde (backend intocado — regressão) e smoke: `darwin-web` servindo o build com tema dark (GET `/` retorna index.html com `data-theme="dark"`)
- [x] 4.3 README: atualizar seção Web mencionando o tema dark estilo Obsidian (paleta por variáveis em `web/src/index.css`, dark fixo no `<html>`)