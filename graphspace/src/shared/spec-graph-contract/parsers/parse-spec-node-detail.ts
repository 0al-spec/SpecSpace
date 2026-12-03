import type { z } from "zod";
import {
  specNodeDetailResponseSchema,
  type SpecNodeDetail,
  type SpecNodeDetailResponse,
} from "../schemas/spec-node-detail";
import { parseScenarioProjection } from "../schemas/spec-node-scenarios";
import type { ParseResult } from "./parse";

const parseIssues = (error: z.ZodError): z.ZodIssue[] => error.issues;

export const parseSpecNodeDetail = (raw: unknown): ParseResult<SpecNodeDetailResponse> => {
  const result = specNodeDetailResponseSchema.safeParse(raw);
  if (!result.success) {
    return { kind: "parse-error", issues: parseIssues(result.error), raw };
  }

  if (result.data.node_id !== result.data.data.id) {
    return {
      kind: "invariant-violation",
      message: `spec-node response id mismatch: node_id='${result.data.node_id}', data.id='${result.data.data.id}'`,
      raw,
    };
  }

  const { scenario_projection: rawProjection, ...detail } = result.data;
  const scenarioProjection = parseScenarioProjection(rawProjection);
  return {
    kind: "ok",
    data:
      scenarioProjection === undefined
        ? detail
        : { ...detail, scenario_projection: scenarioProjection },
  };
};

export type { SpecNodeDetail, SpecNodeDetailResponse };
