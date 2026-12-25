# Spec Delta

## REMOVED Requirements

### Requirement: Tema visual dark (Obsidian)

**Reason**: a UI passa a ter como base o design system do harness OpenCode Desktop (tema "oc-2" dark: carvão `#161616`, acento azul `#3b5cf6`, camadas e raios oficiais), substituindo o tema Obsidian (carvão + violeta) criado na mudança `ui-obsidian-theme`.

**Migration**: substituído pelos requisitos "Tema visual OpenCode (harness desktop)" e "Tipografia do harness (Inter + OpenMono)"; os cenários de tema coberto em todo o chrome e de componentes coerentes continuam valendo via os novos requisitos.

## ADDED Requirements

### Requirement: Tema visual OpenCode (harness desktop)

A interface SHALL adotar o tema dark do harness OpenCode Desktop (tokens extraídos do tema oficial "oc-2": fundo `#161616`, camadas `#242424`–`#5c5c5c`, acento azul `#3b5cf6`/`#a2bcff`, estados success/warning/danger/info do tema), aplicado por variáveis CSS sobre as semânticas do HeroUI v3 e tokens próprios `--oc-*`, ativado por `class="dark" data-theme="dark"` no elemento raiz, cobrindo todo o chrome da aplicação com contraste legível.

#### Scenario: Tema aplicado na inicialização
- **WHEN** a interface é carregada
- **THEN** o fundo é carvão `#161616` com acento azul visível na marca, no composer e nos controles, sem flash de tema claro

#### Scenario: Componentes seguem o tema
- **WHEN** o usuário alterna entre os painéis (conversa, grafo, execução) e abre o modal de aprovação
- **THEN** todos os painéis e o modal usam a mesma paleta do harness (camadas, bordas `rgba(255,255,255,0.06/0.12)` e acento coerentes)

### Requirement: Layout tipo harness (conversas, timeline e composer)

A interface SHALL organizar-se como o harness do OpenCode Desktop: sidebar de conversas (marca, nova conversa, threads com a ativa destacada), barra superior (thread mono + switcher de painéis), timeline de transcript centralada em container de sessão de 744px (estilo documento, sem bolhas) e composer fixo na base. Durante um turno, a timeline SHALL exibir as partes em ordem — raciocínio colapsável, tools com status/preview e texto crescente — preservando os requisitos de streaming, aprovação, threads e painéis.

#### Scenario: Thread ativa destacada
- **WHEN** o usuário seleciona uma thread na sidebar
- **THEN** a linha da thread fica com fundo de camada elevada, texto base e indicador de acento, e o histórico dela carrega na timeline

#### Scenario: Partes de ferramenta ao vivo
- **WHEN** eventos `tool` (start/complete) chegam durante o turno
- **THEN** a timeline exibe uma linha por ferramenta (nome mono, status, preview expansível) na ordem em que ocorreram, ao lado do texto em streaming

#### Scenario: Composer fixo
- **WHEN** a thread está ativa
- **THEN** o composer permanece visível na base com a dica de teclado e o botão de envio habilitado apenas com texto e thread ativa

### Requirement: Tipografia do harness (Inter + OpenMono)

A interface SHALL usar as fontes empacotadas do harness — **Inter** (variável, UI) e **OpenMono** (mono para ids, tools, previews, timestamps e rótulos) — servidas localmente a partir de `web/public/fonts/` com suas licenças (SIL OFL / OFL), sem requisições a CDNs, com fallback para stacks do sistema.

#### Scenario: Fontes locais
- **WHEN** a interface é carregada offline (sem rede externa)
- **THEN** a UI renderiza com Inter e o texto técnico com OpenMono a partir dos arquivos empacotados

#### Scenario: Mono no texto técnico
- **WHEN** a interface exibe ids de thread, nomes de ferramenta, previews ou timestamps
- **THEN** esses textos usam a fonte mono do harness, distintos do texto corrido (Inter)