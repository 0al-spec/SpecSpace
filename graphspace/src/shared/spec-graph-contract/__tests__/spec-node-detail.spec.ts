import { describe, expect, it } from "vitest";
import { parseSpecNodeDetail } from "../parsers/parse-spec-node-detail";

const baseDetail = { node_id: "TRAY-SPEC", data: { id: "TRAY-SPEC", title: "Tray" } };
const nativeProjection = {
  schema_version: "spec_node_scenarios/v1",
  state: "present",
  source: { kind: "specgraph_native", ref: "specification.bdd_scenarios", sha256: "a".repeat(64) },
  native: [
    { id: "TRAY-03", scenario: "Move the tray", steps: ["When I move it", "When I move it"] },
    { id: "TRAY-01", steps: ["Given a tray"] },
  ],
};

describe("optional scenario projection", () => {
  it("preserves ordered native entries and exact linked text", () => {
    const linkedProjection = {
      schema_version: "spec_node_scenarios/v1",
      state: "present",
      source: { kind: "linked_gherkin", ref: "tray_examples", sha256: "b".repeat(64) },
      gherkin_preview: "# language: ru\r\n    Примеры:\r\n      | <цвет> |\r\n",
    };
    for (const scenario_projection of [nativeProjection, linkedProjection]) {
      expect(parseSpecNodeDetail({ ...baseDetail, scenario_projection })).toEqual({
        kind: "ok",
        data: { ...baseDetail, scenario_projection },
      });
    }
  });

  it.each([
    { ...nativeProjection, schema_version: "spec_node_scenarios/v2" },
    { ...nativeProjection, native: [nativeProjection.native[0], nativeProjection.native[0]] },
    { ...nativeProjection, gherkin_preview: "Extra representation" },
    { ...nativeProjection, source: { ...nativeProjection.source, ref: "/hidden/path" } },
  ])("keeps raw node detail when a projection is invalid", (scenario_projection) => {
    expect(parseSpecNodeDetail({ ...baseDetail, scenario_projection })).toEqual({
      kind: "ok",
      data: {
        ...baseDetail,
        scenario_projection: {
          schema_version: "spec_node_scenarios/v1",
          state: "unavailable",
          finding: { code: "invalid_projection" },
        },
      },
    });
  });

  it("distinguishes explicit empty scenarios from an older response", () => {
    expect(parseSpecNodeDetail(baseDetail)).toEqual({ kind: "ok", data: baseDetail });
    const scenario_projection = {
      schema_version: "spec_node_scenarios/v1",
      state: "empty",
      source: nativeProjection.source,
    };
    expect(parseSpecNodeDetail({ ...baseDetail, scenario_projection })).toEqual({
      kind: "ok",
      data: { ...baseDetail, scenario_projection },
    });
  });
});

describe("parseSpecNodeDetail", () => {
  it("parses the focused /api/v1/spec-nodes response shape", () => {
    const result = parseSpecNodeDetail({
      node_id: "SG-SPEC-0001",
      data: {
        id: "SG-SPEC-0001",
        title: "Root ontology",
        kind: "spec",
        status: "linked",
        maturity: 1,
        acceptance: ["Defines the contract"],
        acceptance_evidence: [
          {
            criterion: "Defines the contract",
            evidence: "Specification contains the contract.",
          },
        ],
        specification: {
          objective: "Define the graph contract.",
          scope: { in: ["Nodes"], out: ["Runtime"] },
          terminology: { node: "A governed record." },
          decisions: [{ id: "D1", statement: "Keep YAML canonical." }],
        },
        future_field: { kept: true },
      },
    });

    expect(result.kind).toBe("ok");
    if (result.kind !== "ok") return;
    const specification = result.data.data.specification as Record<string, unknown>;
    expect(specification.objective).toBe("Define the graph contract.");
    expect((result.data.data as Record<string, unknown>).future_field).toEqual({
      kept: true,
    });
  });

  it("rejects responses whose wrapper id disagrees with the raw YAML id", () => {
    const result = parseSpecNodeDetail({
      node_id: "SG-SPEC-0001",
      data: { id: "SG-SPEC-0002" },
    });

    expect(result.kind).toBe("invariant-violation");
  });

  it("returns parse-error for missing raw node data", () => {
    expect(parseSpecNodeDetail({ node_id: "SG-SPEC-0001" }).kind).toBe("parse-error");
  });

  it("accepts loose raw YAML fields for client-side normalization", () => {
    const result = parseSpecNodeDetail({
      node_id: "SG-SPEC-0001",
      data: {
        id: "SG-SPEC-0001",
        depends_on: null,
        inputs: "README.md",
        acceptance: "Defines the contract",
        acceptance_evidence: ["manual evidence note"],
        specification: "draft text",
      },
    });

    expect(result.kind).toBe("ok");
    if (result.kind !== "ok") return;
    expect(result.data.data.inputs).toBe("README.md");
    expect(result.data.data.acceptance_evidence).toEqual(["manual evidence note"]);
  });
});
