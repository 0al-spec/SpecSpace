import { z } from "zod";

const version = "spec_node_scenarios/v1";
const sha256 = /^[a-f0-9]{64}$/;
const safeRef = /^[a-zA-Z0-9_.:-]{1,128}$/;
const authoredText = z.string().refine((value) => value.trim().length > 0);

const sourceFields = {
  ref: z.string().regex(safeRef),
  sha256: z.string().regex(sha256),
  revision: z.string().regex(safeRef).optional(),
};
const nativeSource = z.object({ kind: z.literal("specgraph_native"), ...sourceFields }).strict();
const linkedSource = z.object({ kind: z.literal("linked_gherkin"), ...sourceFields }).strict();
const nativeScenario = z
  .object({
    id: authoredText,
    scenario: authoredText.optional(),
    steps: z.array(authoredText).nonempty(),
  })
  .strict();
const orderedScenarios = z
  .array(nativeScenario)
  .nonempty()
  .refine((entries) => new Set(entries.map(({ id }) => id)).size === entries.length);
const finding = z
  .object({
    code: z.enum([
      "size_limit",
      "source_unavailable",
      "source_mismatch",
      "invalid_source",
      "invalid_selection",
      "invalid_projection",
    ]),
  })
  .strict();

const scenarioSchema = z.union([
  z.object({ schema_version: z.literal(version), state: z.literal("absent") }).strict(),
  z
    .object({
      schema_version: z.literal(version),
      state: z.literal("empty"),
      source: nativeSource,
    })
    .strict(),
  z
    .object({
      schema_version: z.literal(version),
      state: z.literal("present"),
      source: nativeSource,
      native: orderedScenarios,
    })
    .strict(),
  z
    .object({
      schema_version: z.literal(version),
      state: z.literal("present"),
      source: linkedSource,
      gherkin_preview: authoredText,
    })
    .strict(),
  z
    .object({
      schema_version: z.literal(version),
      state: z.enum(["unavailable", "invalid"]),
      finding,
    })
    .strict(),
]);

export type SpecNodeScenarioProjection = z.infer<typeof scenarioSchema>;

export function parseScenarioProjection(raw: unknown): SpecNodeScenarioProjection | undefined {
  if (raw === undefined) return undefined;
  const result = scenarioSchema.safeParse(raw);
  if (!result.success) {
    return {
      schema_version: version,
      state: "unavailable",
      finding: { code: "invalid_projection" },
    };
  }
  if (new TextEncoder().encode(JSON.stringify(result.data)).length > 64 * 1024) {
    return {
      schema_version: version,
      state: "unavailable",
      finding: { code: "size_limit" },
    };
  }
  return result.data;
}
