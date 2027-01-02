import type { ProductActivation, ProductProjection } from "./projection";

// Deliberately fictitious and deterministic. Never used to fill in a missing local file.
export function sampleProjection(): ProductProjection {
  const buildA = "sha256:" + "a".repeat(64);
  const buildB = "sha256:" + "b".repeat(64);
  const released = ["matched", "matched", "matched", "pilot_analogue"] as const;
  const running = [...released, "pilot_analogue"] as const;
  const enabled = [...running, "matched", "matched", "matched"] as const;
  const common = () =>
    ({
      verification: {
        test: "PlayerResume.verifyResumeArgument",
        status: "passed",
        inputMS: 42_000,
      },
      expectedMS: 42_000,
      quality: { metric: "sib", state: "uncollected" },
    }) as const;
  function observed(
    id: "A1" | "B1" | "A2",
    n: number,
    startMS: number,
    endMS?: number,
  ): ProductActivation {
    const regression = id === "B1";
    const build = regression ? buildB : buildA;
    const outcome = regression ? "violated" : "matched";
    return {
      ...common(),
      id,
      configuration: regression ? "B" : "A",
      build,
      installed: build,
      startMS,
      ...(endMS === undefined ? {} : { endMS }),
      enabled: true,
      attempt: `attempt-${n}`,
      operation: `op-${n}`,
      decisionMS: 42_000,
      inputMS: 42_000,
      firstMS: regression ? 0 : 42_000,
      ...(regression ? ({ firstGap: "L8", laterMS: 42_000 } as const) : {}),
      sameVideo: true,
      availability: "available",
      outcome,
      levels: [...enabled, outcome],
    };
  }
  return {
    schema: "speclink.player.lenses.v1",
    policy: "local-reviewer-v1",
    workspace: "speclink",
    node: "SPECLINK-SPEC-0052",
    nodeDigest: "sha256:2368547b39286ebc76192e7eb1b3f82c74358ac145f50e72316cf6b8918033bb",
    pointer: "/acceptance/0",
    criterion: "player.resume.preserves-position",
    revision: "3279a9a0637d50f0dbb1f3e3d24fe4b4ce3cfba8",
    passport: "fp.speclink.player.resume",
    version: "0.1.1",
    passportDigest: "sha256:429a0c4c6541c45b2068104976ea39acd244035bedd4d909660bf7e0573ea289",
    source: "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
    symbol: "Player.resume(run:present:)",
    symbolDigest: "sha256:c757663863ddd0869237dbf990cf5694c54ba4a53a96340bce8844e86236876e",
    binding: "resume-position",
    boundary: "first",
    toleranceMS: 500,
    environment: "isolated",
    channel: "pilot",
    authority: "provider_reported",
    admission: "not_evaluated",
    productionCoverage: "not_evaluated",
    unverified: ["player.resume.handles-expired-token"],
    projectionDigest: "sha256:1111111111111111111111111111111111111111111111111111111111111111",
    policyDigest: "sha256:75c152daf8827a3539f865f406ad489a859349de6942a20aeaa042a7232f5e5c",
    testDigest: "sha256:3333333333333333333333333333333333333333333333333333333333333333",
    activations: [
      {
        ...common(),
        id: "releaseOnly",
        configuration: "A",
        build: buildA,
        installed: buildA,
        startMS: 0,
        endMS: 1_000,
        enabled: true,
        availability: "unknown",
        outcome: "unknown",
        firstGap: "L4",
        levels: [...released, "unknown", "unknown", "unknown", "unknown", "unknown"],
      },
      observed("A1", 2, 1_000, 2_000),
      {
        ...common(),
        id: "B-off",
        configuration: "B",
        build: buildB,
        installed: buildB,
        startMS: 2_000,
        endMS: 3_000,
        enabled: false,
        attempt: "attempt-3",
        availability: "unavailable",
        outcome: "not_evaluated",
        firstGap: "L5",
        levels: [...running, "unavailable", "not_evaluated", "not_evaluated", "not_evaluated"],
      },
      observed("B1", 4, 3_000, 4_000),
      observed("A2", 5, 4_000),
    ],
  };
}

export function measuredProjection(): ProductProjection {
  const result = sampleProjection();
  for (const row of result.activations) {
    row.quality =
      row.configuration === "A"
        ? {
            metric: "sib",
            state: "measured",
            value: 0,
            unit: "count",
            scope: "Player.resume",
            coverage: "complete",
            collector: "pilot_fixture",
          }
        : { metric: "sib", state: "uncollected", incompatible: true };
  }
  return result;
}
