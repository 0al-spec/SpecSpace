// Public API for the SpecGraph contract slice.
// Internals (model/, lib/, fixtures/, __tests__/) are not exported.

export { parseSpecActivityFeed } from "./parsers/parse-spec-activity-feed";
export { parseImplementationWorkIndex } from "./parsers/parse-implementation-work-index";
export { parseProposalSpecTraceIndex } from "./parsers/parse-proposal-spec-trace-index";
export { parseSpecGraph } from "./parsers/parse-spec-graph";
export { parseSpecMarkdownCompile } from "./parsers/parse-spec-markdown-compile";
export { parseSpecMarkdownExport } from "./parsers/parse-spec-markdown-export";
export { parseSpecNodeDetail } from "./parsers/parse-spec-node-detail";
export type { ParseResult } from "./parsers/parse";

export {
  KNOWN_EVENT_TYPES,
  isKnownEventType,
  type KnownEventType,
  type PromptOverlayProvenance,
  type PromptOverlaySourceKind,
  type PromptOverlayStatus,
  type PromptOverlaySummary,
  type SpecActivityEntry,
  type SpecActivityFeed,
} from "./schemas/spec-activity-feed";

export {
  KNOWN_READINESS,
  isKnownReadiness,
  type KnownReadiness,
  type WorkItem,
  type ImplementationWorkIndex,
} from "./schemas/implementation-work-index";

export { MAX_SUPPORTED_VERSION, type KnownArtifactKind } from "./schemas/envelope";

export type {
  ProposalTraceEntry,
  ProposalSpecTraceIndex,
} from "./schemas/proposal-spec-trace-index";

export {
  SPEC_GRAPH_EDGE_KINDS,
  SPEC_GRAPH_EDGE_STATUSES,
  type SpecGraph,
  type SpecGraphDiagnostic,
  type SpecGraphEdge,
  type SpecGraphEdgeKind,
  type SpecGraphEdgeStatus,
  type SpecGraphNode,
  type SpecGraphNodeDiagnostic,
  type SpecGraphResponse,
  type SpecGraphSummary,
} from "./schemas/spec-graph";

export type {
  SpecMarkdownExportScope,
  SpecMarkdownCompileResponse,
  SpecMarkdownExportResponse,
  SpecMarkdownManifest,
} from "./schemas/spec-markdown-export";

export type { SpecNodeDetail, SpecNodeDetailResponse } from "./schemas/spec-node-detail";
export type { SpecNodeScenarioProjection } from "./schemas/spec-node-scenarios";
