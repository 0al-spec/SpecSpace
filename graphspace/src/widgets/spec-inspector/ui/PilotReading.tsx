import type { ProductProjection } from "@/entities/player-rollout";
import type { SpecNodeDetailResponse } from "@/shared/spec-graph-contract";
import { ProductLenses } from "./ProductLenses";

const declaration =
  "For player.resume.preserves-position, the first frame shown after resume of the same video must be within 0.5 seconds inclusive of the expected media time. Fix the expectation independently before resume. Use a known player position, including zero, for this video in the current app session. If this video has no known player position in this session, use the saved API position.";

type Props = {
  nodeId: string;
  detail: SpecNodeDetailResponse | null;
  projection: ProductProjection | null;
};

export function PilotReading({ nodeId, detail, projection }: Readonly<Props>) {
  if (nodeId !== "SPECLINK-SPEC-0052") return null;
  if (
    !projection ||
    detail?.node_id !== projection.node ||
    detail.data.id !== nodeId ||
    typeof detail.node_sha256 !== "string" ||
    !/^[0-9a-f]{64}$/.test(detail.node_sha256) ||
    projection.nodeDigest !== `sha256:${detail.node_sha256}` ||
    !Array.isArray(detail.data.acceptance) ||
    detail.data.acceptance[0] !== declaration
  ) {
    return <p role="status">Product lenses unavailable for this criterion revision.</p>;
  }

  return <ProductLenses key={projection.projectionDigest} data={projection} />;
}
