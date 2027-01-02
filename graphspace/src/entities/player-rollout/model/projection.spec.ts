import { describe, expect, it } from "vitest";
import { measuredProjection, sampleProjection } from "./fixtures";
import { parseProductProjection, type ProductProjection } from "./projection";

describe("approved local Player projection", () => {
  it("preserves the failed first frame independently of the passed argument probe and later correction", () => {
    const pilot = sampleProjection();
    expect(parseProductProjection(pilot)).toEqual(pilot);
    const row = pilot.activations[3];
    delete row.inputMS;
    row.levels[6] = "unknown";
    row.firstGap = "L6";
    expect(parseProductProjection(pilot)?.activations[3]).toMatchObject({
      operation: "op-4",
      firstGap: "L6",
      firstMS: 0,
      laterMS: 42_000,
      verification: { status: "passed", inputMS: 42_000 },
      outcome: "violated",
    });
    delete row.firstMS;
    delete row.sameVideo;
    row.levels[8] = row.outcome = "unknown";
    expect(parseProductProjection(pilot)?.activations[3].outcome).toBe("unknown");
  });

  it("accepts missing exposure and a fresh rollback attempt without an operation", () => {
    const pilot = sampleProjection();
    const row = pilot.activations[3];
    row.levels[5] = row.availability = "unknown";
    row.firstGap = "L5";
    const rollback = pilot.activations[4];
    delete rollback.operation;
    delete rollback.firstMS;
    delete rollback.sameVideo;
    delete rollback.decisionMS;
    delete rollback.inputMS;
    rollback.levels.fill("unknown", 5);
    rollback.availability = rollback.outcome = "unknown";
    rollback.firstGap = "L5";
    expect(parseProductProjection(pilot)).toEqual(pilot);
  });

  it("keeps an uncollected verification distinct from a missing observation", () => {
    const pilot = sampleProjection();
    for (const row of pilot.activations) {
      row.verification = { test: "PlayerResume.verifyResumeArgument", status: "uncollected" };
    }
    expect(parseProductProjection(pilot)?.activations[3].outcome).toBe("violated");
  });

  it.each([
    ["unknown root", { private: "restricted" }],
    ["foreign policy", { policy: "reviewer-v2" }],
    ["foreign policy pin", { policyDigest: "sha256:" + "e".repeat(64) }],
    ["wrong revision", { revision: "b".repeat(40) }],
    ["wrong passport", { passportDigest: "sha256:" + "b".repeat(64) }],
    ["foreign node", { node: "SPECLINK-SPEC-0053" }],
    ["wrong pointer", { pointer: "/acceptance/1" }],
    ["admission", { admission: "passed" }],
    ["different profile", { workspace: "experimental" }],
    ["missing inventory", { unverified: [] }],
    ["untyped id", { source: "file:///private" }],
  ])("rejects %s", (_, fields) => {
    expect(parseProductProjection({ ...sampleProjection(), ...fields })).toBeNull();
  });

  it("rejects crossed, stale, inconsistent and unsupported witnesses", () => {
    const changes: Record<string, (rows: ProductProjection["activations"]) => void> = {
      order: (rows) => {
        rows.reverse();
      },
      alias: (rows) => {
        rows[4].operation = rows[1].operation;
      },
      attempt: (rows) => {
        rows[3].attempt = "attempt-2";
      },
      stale: (rows) => {
        rows[4].build = rows[4].installed = rows[3].build;
      },
      interval: (rows) => {
        rows[2].startMS--;
      },
      open: (rows) => {
        rows[4].endMS = 5_000;
      },
      missing: (rows) => {
        rows.pop();
      },
      configuration: (rows) => {
        rows[3].configuration = "A";
      },
      disabled: (rows) => {
        rows[2].inputMS = 0;
      },
      command: (rows) => {
        delete rows[3].inputMS;
      },
      frame: (rows) => {
        rows[3].firstMS = 42_000;
      },
      gap: (rows) => {
        delete rows[3].firstGap;
      },
      video: (rows) => {
        delete rows[3].sameVideo;
      },
      exposure: (rows) => {
        rows[3].availability = "unknown";
      },
      verification: (rows) => {
        delete rows[3].verification.inputMS;
      },
      crossedTest: (rows) => {
        rows[4].verification = { test: "PlayerResume.verifyResumeArgument", status: "uncollected" };
      },
      buildPair: (rows) => {
        rows[1].build = rows[1].installed = rows[3].build;
      },
      disabledAlias: (rows) => {
        rows[2].operation = "op-3";
      },
      releaseOnly: (rows) => {
        rows[0].inputMS = 42_000;
        rows[0].operation = "op-1";
      },
      missedLaunch: (rows) => {
        rows[0].attempt = "attempt-1";
      },
      time: (rows) => {
        rows[3].firstMS = 91;
      },
      syntheticLater: (rows) => {
        rows[4].laterMS = 0;
        rows[4].firstGap = "L8";
      },
      testVsRuntime: (rows) => {
        rows[3].verification.inputMS = 0;
      },
      private: (rows) => {
        Object.assign(rows[3].verification, { session: "foreign" });
      },
      gallery: (rows) => {
        rows[1].quality = measuredProjection().activations[1].quality;
      },
      incompatible: (rows) => {
        rows[3].quality = measuredProjection().activations[3].quality;
      },
    };
    for (const [name, change] of Object.entries(changes)) {
      const input = sampleProjection();
      change(input.activations);
      expect(parseProductProjection(input), name).toBeNull();
    }
  });
});
