# Spec Delta

## ADDED Requirements

### Requirement: Tema visual dark (Obsidian)

A interface SHALL adotar um tema dark no estilo Obsidian (fundo carvão, acento violeta, bolha do usuário em violeta escuro), aplicado por variáveis CSS do HeroUI v3 e tokens próprios do chat, ativado por `class="dark" data-theme="dark"` no elemento raiz, cobrindo todo o chrome da aplicação com contraste legível.

#### Scenario: Tema aplicado na inicialização
- **WHEN** a interface é carregada
- **THEN** o fundo é carvão escuro com acento violeta visível na marca, no compositor e nos controles, sem flash de tema claro

#### Scenario: Componentes seguem o tema
- **WHEN** o usuário alterna entre os painéis (conversa, grafo, execução) e abre o modal de aprovação
- **THEN** todos os painéis e o modal usam a mesma paleta dark (superfícies, bordas e acento coerentes)

### Requirement: Acabamento visual polido

A interface SHALL tratar acabamentos visíveis de qualidade: rolagem contida dentro de cada painel (o scroll não vaza para a página), scrollbar discreta e fina, seleção de texto com o acento do tema, estado de foco visível para navegação por teclado e transições de cor sutis que respeitem `prefers-reduced-motion`.

#### Scenario: Scroll contido no painel
- **WHEN** o usuário rola até o fim da lista de mensagens (ou de grafo/trace) e continua o gesto
- **THEN** apenas o painel rola; o resto da página não se move

#### Scenario: Foco visível por teclado
- **WHEN** o usuário navega por controles com Tab
- **THEN** o controle focado exibe um anel de foco no acento do tema

#### Scenario: Movimento reduzido
- **WHEN** o sistema do usuário está com movimento reduzido (`prefers-reduced-motion`)
- **THEN** transições/animações da interface são desligadas ou encurtadas a ponto de serem imperceptíveis