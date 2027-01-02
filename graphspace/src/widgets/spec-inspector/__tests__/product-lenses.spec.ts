import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { sampleProjection } from "@/entities/player-rollout";
import type { SpecNodeDetailResponse } from "@/shared/spec-graph-contract";
import { PilotReading } from "../ui/PilotReading";
import { ProductLenses } from "../ui/ProductLenses";

const data = sampleProjection();
const nodeId = data.node;
const detail: SpecNodeDetailResponse = {
  node_id: nodeId,
  node_sha256: data.nodeDigest.slice(7),
  data: {
    id: nodeId,
    acceptance: [
      "For player.resume.preserves-position, the first frame shown after resume of the same video must be within 0.5 seconds inclusive of the expected media time. Fix the expectation independently before resume. Use a known player position, including zero, for this video in the current app session. If this video has no known player position in this session, use the saved API position.",
    ],
  },
};

describe("the local Player inspector", () => {
  it("binds B1 to the selected criterion and full projection address", () => {
    const html = renderToStaticMarkup(
      createElement(PilotReading, { nodeId, detail, projection: data }),
    );
    expect(html).toContain("Criterion violated");
    expect(html).toContain("Mismatch · L8 First frame");
    for (const id of [
      data.revision,
      data.projectionDigest,
      data.policyDigest,
      data.symbolDigest,
      data.testDigest,
      data.pointer,
      data.unverified[0],
      "/activations/3",
      "op-4",
    ]) {
      expect(html).toContain(id);
    }
  });

  it.each([
    ["missing detail", null],
    ["missing digest", { ...detail, node_sha256: undefined }],
    ["stale digest", { ...detail, node_sha256: "0".repeat(64) }],
    ["foreign node", { ...detail, node_id: "SPECLINK-SPEC-0053" }],
    ["foreign declaration", { ...detail, data: { ...detail.data, id: "SPECLINK-SPEC-0053" } }],
    [
      "different criterion",
      { ...detail, data: { ...detail.data, acceptance: ["Other criterion"] } },
    ],
  ] as const)("withholds readings for %s", (_, response) => {
    const html = renderToStaticMarkup(
      createElement(PilotReading, { nodeId, detail: response, projection: data }),
    );
    expect(html).toContain("unavailable");
    expect(html).not.toContain("op-4");
    expect(html).not.toContain(data.projectionDigest);
  });

  it("displays the adopted rule alone on a regular reading", () => {
    const html = renderToStaticMarkup(
      createElement(ProductLenses, { data, initialLens: "Intent" }),
    );
    expect(html).toContain("Adopted rule");
    expect(html).not.toContain("Proposal only");
  });

  it("discards foreign operations even when the next activation reuses the A build", () => {
    const pilot = sampleProjection();
    const rollback = pilot.activations[4];
    delete rollback.operation;
    delete rollback.firstMS;
    delete rollback.sameVideo;
    delete rollback.decisionMS;
    delete rollback.inputMS;
    rollback.levels.fill("unknown", 5);
    rollback.availability = rollback.outcome = "unknown";
    rollback.firstGap = "L5";
    const show = (initialActivation: "B1" | "A2") =>
      renderToStaticMarkup(
        createElement(ProductLenses, {
          data: pilot,
          initialActivation,
          initialLens: "Runtime",
        }),
      );
    expect(show("B1")).toContain("op-4");
    const html = show("A2");
    expect(html).toContain("First gap · L5 Exposure");
    expect(html).toContain("Outcome unknown");
    expect(html).toContain("No operation");
    expect(html).not.toMatch(/op-[245]|Criterion met|Criterion violated/);
  });

  it("keeps a missing input and a witnessed first-frame violation visible together", () => {
    const pilot = sampleProjection();
    const row = pilot.activations[3];
    delete row.inputMS;
    row.levels[6] = "unknown";
    row.firstGap = "L6";
    const html = renderToStaticMarkup(createElement(ProductLenses, { data: pilot }));
    const runtime = renderToStaticMarkup(
      createElement(ProductLenses, { data: pilot, initialLens: "Runtime" }),
    );
    expect(runtime).toContain("The play command argument is missing.");
    expect(runtime).toContain("First gap · L6 Execution");
    expect(html).toContain("First gap · L6 Execution");
    expect(html).toContain("Criterion violated");
    expect(html).toContain("0 s");
  });
});
