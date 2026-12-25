# Design

## Contexto

Frontend em `web/` (Vite + React 19 + TS + Tailwind v4 + HeroUI v3). HeroUI v3 é **CSS-driven**: componentes leem variáveis semânticas (`--background`, `--accent`, `--field-*`…) do elemento raiz; dark mode = `class="dark"` / `data-theme="dark"` no `<html>` + overrides dessas variáveis (docs oficiais: getting-started/dark-mode e /theming). Sem Provider, sem JS de tema.

## Decisões

### D1 — Tema por bloco único de variáveis CSS

Um bloco `:root, .dark, [data-theme="dark"]` em `web/src/index.css` (após os dois `@import`) sobrescreve as variáveis semânticas do HeroUI e define tokens próprios do chat com prefixo `--darwin-*` (sidebar, superfícies, bolha do usuário, acentos). Trocar de tema = trocar o bloco; adicionar tema light depois = adicionar um segundo bloco sob `[data-theme="light"]`. Não misturar tokens HeroUI e `--darwin-*` no mesmo papel: HeroUI para componentes da lib, `--darwin-*` para chrome/layout do chat.

### D2 — Paleta Obsidian

| Papel | Valor | Observação |
| --- | --- | --- |
| `--background` / chat bg | `#1e1e1e` | carvão Obsidian |
| sidebar | `#232323` | um degrau acima do fundo |
| superfície (bolhas, cards) | `#262626` | |
| superfície 2 (ativo, tags) | `#303030` | |
| bordas | `#383838` / `rgba(255,255,255,0.09)` | sutis, sem "gaveta" clara |
| texto | `#dcdcdc` | contraste ≈ 12:1 no fundo |
| muted | `#949494` | ≈ 4.9:1 — só texto auxiliar/large |
| acento | `#9d8cff` | violeta Obsidian; strong `#b3a5ff` |
| acento foreground | `#17141f` | texto sobre acento |
| bolha usuário | bg `#3d3560` / fg `#efecff` | violeta escuro, distinto do carvão |
| success/warning/danger | `#5ecb8f` / `#e0b457` / `#e06c6c` | dessaturados p/ dark |

Decisões: **hex simples** (não oklch) para legibilidade/manutenção por quem edits o CSS; sem `@layer` extra (o bloco vem depois dos imports e vence por especificidade/cascata); `color-scheme: dark` para nativos (scrollbar, inputs).

### D3 — Dark fixo no `<html>`

`web/index.html`: `class="dark" data-theme="dark"` + `bg-background text-foreground` no `<body>`. Sem switcher (fora de escopo); o hook `useTheme` do HeroUI não é usado.

### D4 — Componentes tematizados sem reescrever estrutura

Só classes/valores mudam:
- **Sidebar**: marca "Darwin" com ponto de acento + glow (`shadow-[0_0_8px_var(--darwin-accent)]`); thread ativa = `--darwin-surface-2` + texto forte; hover com `transition-colors`; `border-white/10` como separador.
- **Bolhas**: `rounded-2xl` com canto "de cauda" menor (`rounded-br-md` usuário / `rounded-bl-md` IA) — identidade de chat; usuário à direita em violeta, IA à esquerda em superfície.
- **GraphView**: paleta própria em constante `GRAPH` (fill/stroke/texto/ativo) espelhando os tokens; nó ativo = fill de acento + stroke strong; terminais (`__start__`/`__end__`) em pílula (`rx=H/2`) e fill mais escuro; legenda no rodapé.
- **TraceView**: `TypeTag` com tons por tipo (nó = superfície 2/muted; tool = âmbar escuro `#3a2f16`/`#e8c468`; aprovação = violeta escuro `#2f2a4d`/`#c3b6ff`); cards `rounded-xl` + borda `--darwin-border`; preview em `bg-black/25`.
- **ApprovalModal**: preview `bg-black/25` + texto `#c9c9c9`; restante herda do tema (Modal/Button do HeroUI já leem as variáveis).

### D5 — Polish (acabamento)

Regras aplicadas (checklist do skill de polish de UI):
- `overscroll-behavior: contain` (`overscroll-contain`) em todo container rolável (chat, grafo, trace, `<pre>` do modal) para o scroll não vazar para a página;
- scrollbar fina: `scrollbar-width: thin` + `::-webkit-scrollbar` discreto (thumb `rgba(255,255,255,0.14)`, trilha transparente);
- `::selection` com fundo de acento (30%) — seleção legível no dark;
- `:focus-visible` com anel `2px solid var(--accent)` + offset (teclado visível sobre dark);
- transições só de cor (`transition-colors`), e bloco `@media (prefers-reduced-motion: reduce)` desligando animações;
- `-webkit-font-smoothing: antialiased` no body;
- hover apenas onde pointer flutua: Tailwind v4 já compila `hover:` sob `@media (hover: hover)` — sem ação extra.

### D6 — Sem dependências novas

Sem fontes empacotadas/CDN (stack do sistema: a mesma do Obsidian por padrão), sem libs de ícone/grafo. `web/src/App.css` (template Vite, ninguém importa) é removido.

## Riscos

- **Conflito de variáveis HeroUI**: se o `@heroui/styles` usar nomes diferentes para algum token (ex.: campo de input), o componente mantém o valor default do tema dark da lib — degradação suave, verificável no build/preview.
- **Contraste de muted**: `#949494` fica abaixo de 7:1 — aceitável para texto auxiliar (WCAG AA exige 4.5:1 para normal text; 4.9:1 passa), mas nunca para texto essencial pequeno sobre superfícies mais claras.