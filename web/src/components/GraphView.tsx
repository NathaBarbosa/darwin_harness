import { useEffect, useState } from "react";

import type { GraphData } from "../types";

const NODE_W = 150;
const NODE_H = 48;
const GAP_X = 110;
const GAP_Y = 40;

/** Paleta do grafo — tokens do tema OpenCode (oc-2 dark). */
const GRAPH = {
  edge: "#484848",
  nodeFill: "#242424", // layer-01
  nodeStroke: "rgba(255, 255, 255, 0.12)", // border-strong
  nodeText: "#dbdbdb",
  terminalFill: "#080808", // bg-deep
  activeFill: "#3b5cf6", // accent (blue-600)
  activeStroke: "#a2bcff", // accent-text (blue-400)
  activeText: "#ffffff",
} as const;

interface Positioned {
  id: string;
  name: string;
  x: number;
  y: number;
}

/** Layout em camadas (BFS a partir de __start__): profundidade → x, posição → y. */
function layout(graph: GraphData) {
  const adjacency = new Map<string, string[]>();
  for (const edge of graph.edges) {
    const list = adjacency.get(edge.source) ?? [];
    list.push(edge.target);
    adjacency.set(edge.source, list);
  }
  const start = graph.nodes.find((n) => n.id === "__start__")?.id ?? graph.nodes[0]?.id;
  const depth = new Map<string, number>();
  if (start !== undefined) {
    depth.set(start, 0);
    const queue = [start];
    while (queue.length > 0) {
      const cur = queue.shift() as string;
      for (const next of adjacency.get(cur) ?? []) {
        if (!depth.has(next)) {
          depth.set(next, (depth.get(cur) ?? 0) + 1);
          queue.push(next);
        }
      }
    }
  }
  let maxDepth = 0;
  for (const d of depth.values()) maxDepth = Math.max(maxDepth, d);
  const layers = new Map<number, Array<{ id: string; name: string }>>();
  for (const node of graph.nodes) {
    const d = depth.get(node.id) ?? maxDepth + 1;
    const list = layers.get(d) ?? [];
    list.push(node);
    layers.set(d, list);
  }
  const positions = new Map<string, Positioned>();
  let maxLayerSize = 1;
  for (const list of layers.values()) maxLayerSize = Math.max(maxLayerSize, list.length);
  for (const [d, list] of layers) {
    list.forEach((node, i) => {
      positions.set(node.id, {
        id: node.id,
        name: node.name,
        x: d * (NODE_W + GAP_X),
        y: i * (NODE_H + GAP_Y),
      });
    });
  }
  const width = Math.max(200, maxDepth * (NODE_W + GAP_X) + NODE_W + 40);
  const height = Math.max(120, maxLayerSize * (NODE_H + GAP_Y) + 40);
  return { positions, width, height };
}

/** Path da aresta: frente → reta borda a borda; volta/mesma camada → curva por cima. */
function edgePath(from: Positioned, to: Positioned): string {
  const x1 = from.x + NODE_W / 2;
  const x2 = to.x + NODE_W / 2;
  const y1 = from.y + NODE_H / 2;
  const y2 = to.y + NODE_H / 2;
  if (x2 > x1) {
    return `M ${from.x + NODE_W} ${y1} L ${to.x} ${y2}`;
  }
  const midY = Math.min(y1, y2) - 30;
  return `M ${x1} ${from.y} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${to.y}`;
}

/**
 * Visualização do grafo do agente — SVG próprio (sem libs de grafo):
 * nós rotulados, arestas com seta, condicionais tracejadas e destaque
 * do nó ativo durante a execução (prop `activeNode`, eventos `step`).
 */
export function GraphView({ activeNode }: { activeNode: string | null }) {
  const [graph, setGraph] = useState<GraphData | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/graph")
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return (await res.json()) as GraphData;
      })
      .then((data) => {
        if (!cancelled) setGraph(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(String(err));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (error) {
    return <p className="p-4 text-sm text-[var(--oc-danger)]">Erro ao carregar grafo: {error}</p>;
  }
  if (!graph) {
    return <p className="p-4 text-sm text-[var(--oc-text-muted)]">Carregando grafo…</p>;
  }

  const { positions, width, height } = layout(graph);
  return (
    <div className="h-full overflow-auto overscroll-contain p-4">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="mx-auto block"
        style={{ width: "100%", maxWidth: width, height: "auto" }}
      >
        <defs>
          <marker
            id="arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill={GRAPH.edge} />
          </marker>
        </defs>
        {graph.edges.map((edge, i) => {
          const from = positions.get(edge.source);
          const to = positions.get(edge.target);
          if (!from || !to) return null;
          return (
            <path
              key={i}
              d={edgePath(from, to)}
              fill="none"
              stroke={GRAPH.edge}
              strokeWidth={1.5}
              strokeDasharray={edge.conditional ? "6 4" : undefined}
              markerEnd="url(#arrow)"
            />
          );
        })}
        {[...positions.values()].map((p) => {
          const isActive = activeNode != null && (p.id === activeNode || p.name === activeNode);
          const isTerminal = p.id === "__start__" || p.id === "__end__";
          return (
            <g key={p.id}>
              <rect
                x={p.x}
                y={p.y}
                width={NODE_W}
                height={NODE_H}
                rx={isTerminal ? NODE_H / 2 : 12}
                fill={isActive ? GRAPH.activeFill : isTerminal ? GRAPH.terminalFill : GRAPH.nodeFill}
                stroke={isActive ? GRAPH.activeStroke : GRAPH.nodeStroke}
                strokeWidth={isActive ? 2 : 1.25}
              />
              <text
                x={p.x + NODE_W / 2}
                y={p.y + NODE_H / 2 + 4}
                textAnchor="middle"
                fontSize={13}
                fill={isActive ? GRAPH.activeText : GRAPH.nodeText}
              >
                {p.name}
              </text>
            </g>
          );
        })}
      </svg>
      <p className="mt-2 text-center font-mono text-[11px] text-[var(--oc-text-faint)]">
        {activeNode ? `executando: ${activeNode}` : "aresta tracejada = condicional"}
      </p>
    </div>
  );
}