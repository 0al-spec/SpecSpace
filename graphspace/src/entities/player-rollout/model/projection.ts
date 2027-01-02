import { z } from "zod";

const digest = z.string().regex(/^sha256:[0-9a-f]{64}$/);
const milliseconds = z.number().int().min(0).max(60_000);
const time = z.number().int().min(0).max(Number.MAX_SAFE_INTEGER);
const level = z.enum([
  "matched",
  "unknown",
  "violated",
  "unavailable",
  "inapplicable",
  "pilot_analogue",
  "not_evaluated",
]);

const quality = z.discriminatedUnion("state", [
  z
    .object({
      metric: z.literal("sib"),
      state: z.literal("uncollected"),
      incompatible: z.literal(true).optional(),
    })
    .strict(),
  z
    .object({
      metric: z.literal("sib"),
      state: z.literal("measured"),
      value: z.literal(0),
      unit: z.literal("count"),
      scope: z.literal("Player.resume"),
      coverage: z.literal("complete"),
      collector: z.literal("pilot_fixture"),
    })
    .strict(),
]);

const activation = z
  .object({
    id: z.enum(["releaseOnly", "A1", "B-off", "B1", "A2"]),
    configuration: z.enum(["A", "B"]),
    build: digest,
    installed: digest,
    startMS: time,
    endMS: time.optional(),
    enabled: z.boolean(),
    verification: z
      .object({
        test: z.literal("PlayerResume.verifyResumeArgument"),
        status: z.enum(["passed", "uncollected"]),
        inputMS: milliseconds.optional(),
      })
      .strict(),
    attempt: z
      .string()
      .regex(/^attempt-[1-5]$/)
      .optional(),
    operation: z
      .string()
      .regex(/^op-[1-5]$/)
      .optional(),
    expectedMS: z.literal(42_000),
    decisionMS: milliseconds.optional(),
    inputMS: milliseconds.optional(),
    firstMS: milliseconds.optional(),
    laterMS: milliseconds.optional(),
    sameVideo: z.boolean().optional(),
    availability: z.enum(["unknown", "available", "unavailable"]),
    outcome: z.enum(["matched", "violated", "unknown", "not_evaluated"]),
    firstGap: z.enum(["L0", "L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8"]).optional(),
    levels: z.array(level).length(9),
    quality,
  })
  .strict();

const projection = z
  .object({
    schema: z.literal("speclink.player.lenses.v1"),
    policy: z.literal("local-reviewer-v1"),
    workspace: z.literal("speclink"),
    node: z.literal("SPECLINK-SPEC-0052"),
    nodeDigest: z.literal(
      "sha256:2368547b39286ebc76192e7eb1b3f82c74358ac145f50e72316cf6b8918033bb",
    ),
    pointer: z.literal("/acceptance/0"),
    criterion: z.literal("player.resume.preserves-position"),
    revision: z.literal("3279a9a0637d50f0dbb1f3e3d24fe4b4ce3cfba8"),
    passport: z.literal("fp.speclink.player.resume"),
    version: z.literal("0.1.1"),
    passportDigest: z.literal(
      "sha256:429a0c4c6541c45b2068104976ea39acd244035bedd4d909660bf7e0573ea289",
    ),
    source: z.string().regex(/^[0-9a-f]{40}$/),
    symbol: z.literal("Player.resume(run:present:)"),
    symbolDigest: z.literal(
      "sha256:c757663863ddd0869237dbf990cf5694c54ba4a53a96340bce8844e86236876e",
    ),
    binding: z.literal("resume-position"),
    boundary: z.literal("first"),
    toleranceMS: z.literal(500),
    environment: z.literal("isolated"),
    channel: z.literal("pilot"),
    authority: z.literal("provider_reported"),
    admission: z.literal("not_evaluated"),
    productionCoverage: z.literal("not_evaluated"),
    unverified: z.tuple([z.literal("player.resume.handles-expired-token")]),
    projectionDigest: digest,
    policyDigest: z.literal(
      "sha256:75c152daf8827a3539f865f406ad489a859349de6942a20aeaa042a7232f5e5c",
    ),
    testDigest: digest,
    activations: z.array(activation).length(5),
  })
  .strict();

export type ProductProjection = z.infer<typeof projection>;
export type ProductActivation = ProductProjection["activations"][number];

const plan = [
  ["releaseOnly", "A", true],
  ["A1", "A", true],
  ["B-off", "B", false],
  ["B1", "B", true],
  ["A2", "A", true],
] as const;

function playbackEffect(row: ProductActivation) {
  const status = row.levels[7];
  return status === "matched" || status === "violated" ? status : "unknown";
}

function firstFrameFinding(row: ProductActivation) {
  if (row.firstMS === undefined) return "unknown";
  const inRange = Math.abs(row.firstMS - row.expectedMS) <= 500;
  return row.sameVideo && inRange ? "matched" : "violated";
}

function playbackLevels(row: ProductActivation) {
  if (row.availability === "unavailable") {
    return ["not_evaluated", "not_evaluated", "not_evaluated"];
  }
  // A missing command can leave L6 unknown while still preserving an
  // independently observed effect and first frame for this same operation.
  const execution = row.decisionMS !== undefined && row.inputMS !== undefined;
  return [execution ? "matched" : "unknown", playbackEffect(row), firstFrameFinding(row)];
}

function consistentLevels(row: ProductActivation): boolean {
  const launch = row.levels[4];
  if (launch !== "unknown" && launch !== "pilot_analogue") return false;
  if (row.enabled ? row.availability === "unavailable" : row.availability === "available")
    return false;
  const exposure = row.availability === "available" ? "matched" : row.availability;
  const expected = [
    "matched",
    "matched",
    "matched",
    "pilot_analogue",
    launch,
    exposure,
    ...playbackLevels(row),
  ];
  const gap = expected.findIndex((state) => state !== "matched" && state !== "pilot_analogue");
  return (
    row.levels.every((state, index) => state === expected.at(index)) &&
    row.outcome === row.levels[8] &&
    row.firstGap === (gap < 0 ? undefined : `L${gap}`)
  );
}

function consistentWitnesses(row: ProductActivation, ordinal: number): boolean {
  if ((row.firstMS === undefined) !== (row.sameVideo === undefined)) return false;
  const started =
    row.decisionMS !== undefined ||
    row.inputMS !== undefined ||
    playbackEffect(row) !== "unknown" ||
    row.firstMS !== undefined ||
    row.laterMS !== undefined;
  if (row.operation !== (started ? `op-${ordinal}` : undefined)) return false;
  if (started && !row.enabled) return false;
  if (ordinal === 1) {
    return (
      !started &&
      row.attempt === undefined &&
      row.levels[4] === "unknown" &&
      row.availability === "unknown"
    );
  }
  return (
    row.attempt === `attempt-${ordinal}` &&
    (row.firstMS ?? 0) % 100 === 0 &&
    (row.laterMS ?? 0) % 100 === 0
  );
}

function consistentHistory(rows: ProductActivation[]): boolean {
  const [a, , b] = rows;
  if (a.build === b.build || a.startMS !== 0) return false;
  return rows.every((row, index) => {
    const step = plan.at(index);
    if (!step) return false;
    const [id, configuration, enabled] = step;
    const binary = configuration === "A" ? a : b;
    const next = rows[index + 1];
    return (
      row.id === id &&
      row.configuration === configuration &&
      row.enabled === enabled &&
      row.build === binary.build &&
      row.installed === row.build &&
      row.endMS === next?.startMS &&
      (!next || row.startMS < next.startMS) &&
      row.verification.status === binary.verification.status &&
      row.verification.inputMS === (row.verification.status === "passed" ? 42_000 : undefined) &&
      consistentLevels(row) &&
      consistentWitnesses(row, index + 1)
    );
  });
}

export function parseProductProjection(input: unknown): ProductProjection | null {
  const result = projection.safeParse(input);
  if (!result.success || !consistentHistory(result.data.activations)) return null;
  // Only the catalog constructs fixture measurements. No collector runs in this pilot.
  if (
    result.data.activations.some(
      ({ quality }) => quality.state !== "uncollected" || quality.incompatible,
    )
  ) {
    return null;
  }
  return result.data;
}
