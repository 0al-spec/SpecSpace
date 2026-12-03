import type {
  SpecGraphCanvasLayoutOverrides,
  SpecGraphCanvasLayoutPosition,
} from "./layout-overrides";

type PositionedNode = { id: string; position: SpecGraphCanvasLayoutPosition };

export type SpecGraphCanvasSubgraphDrag = {
  root: PositionedNode;
  descendants: readonly PositionedNode[];
};

export function captureSpecGraphCanvasSubgraphDrag(
  root: PositionedNode,
  visibleNodes: readonly PositionedNode[],
  descendantIds: ReadonlySet<string> | undefined,
): SpecGraphCanvasSubgraphDrag | null {
  if (!descendantIds?.size) return null;
  const descendants = visibleNodes.filter((node) => descendantIds.has(node.id));
  return descendants.length > 0 ? { root, descendants } : null;
}

export function translateSpecGraphCanvasSubgraphDrag(
  drag: SpecGraphCanvasSubgraphDrag,
  position: SpecGraphCanvasLayoutPosition,
): SpecGraphCanvasLayoutOverrides {
  const dx = position.x - drag.root.position.x;
  const dy = position.y - drag.root.position.y;
  return Object.fromEntries([
    [drag.root.id, position],
    ...drag.descendants.map(
      ({ id, position }) => [id, { x: position.x + dx, y: position.y + dy }] as const,
    ),
  ]);
}
