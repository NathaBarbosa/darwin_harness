# Proposal

## Why

A interface web atual é funcional, mas visualmente plana: paleta clara genérica (neutros do template), bolhas sem identidade e painéis (grafo/trace/modal) sem coerência de tema. O usuário pediu uma UI **mais bonita** com tema **parecido com o Obsidian**: carvão escuro, acento violeta e acabamentos discretos. Um tema bem resolvido dá ao copiloto uma identidade visual própria e reduz cansaço visual em sessões longas de chat.

## What Changes

- **Tema dark estilo Obsidian** aplicado por variáveis CSS: bloco único em `web/src/index.css` sobrescreve as variáveis semânticas do HeroUI v3 (`--background`, `--accent`, `--field-*`, `--danger`…) e define tokens próprios do chat (`--darwin-*`); dark ativado por `class="dark" data-theme="dark"` no `<html>` (HeroUI v3 é CSS-driven, sem Provider).
- **Paleta**: fundo carvão (`#1e1e1e`), superfícies `#262626`/`#303030`, acento violeta Obsidian (`#9d8cff`/`#b3a5ff`), bolha do usuário em violeta escuro (`#3d3560`), status (success/warning/danger) reajustados para dark.
- **Componentes tematizados**: sidebar (marca com ponto de acento + glow), bolhas de mensagem (cantos assimétricos, superfície escura), compositor, `GraphView` (nós/arestas/ativo na paleta), `TraceView` (tags por tipo), `ApprovalModal` (preview em superfície escura).
- **Acabamento visual (polish)**: scrollbar fina e discreta, `::selection` com o acento, `:focus-visible` com anel de acento, `overscroll-behavior: contain` nos painéis roláveis, transições de cor sutis com respeito a `prefers-reduced-motion`, antialiasing.
- **Limpeza**: remover `web/src/App.css` (sobra do template Vite, sem importação).

## Capabilities

### New Capabilities

(nenhuma)

### Modified Capabilities

- `web-ui`: ADDED "Tema visual dark (Obsidian)" e "Acabamento visual polido" — requisitos de tema/acabamento sem alterar os requisitos funcionais existentes (streaming, aprovação, threads, grafo, trace, painéis).

## Impact

- **Código**: apenas `web/` (`index.html`, `src/index.css`, `src/App.tsx`, `src/components/*`, remoção de `src/App.css`). Backend, API e testes Python inalterados.
- **Dependências**: nenhuma nova (sem fontes/ícones externos — stack de fontes do sistema).
- **Acessibilidade**: contraste verificado por construção (texto `#dcdcdc` sobre `#1e1e1e` ≈ 12:1; acento sobre escuro para estados ativos); foco visível mantido.
- **Fora de escopo**: theme switcher light/dark (dark é o tema; a arquitetura por variáveis permite adicionar light depois), fontes empacotadas, animações de entrada de mensagens, redesign de layout/fluxo.