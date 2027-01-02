import { useState } from "react";
import type { ProductActivation, ProductProjection } from "@/entities/player-rollout";
import styles from "./ProductLenses.module.css";

const questions = {
  Intent: "Where should playback start?",
  Implementation: "Which code selects the position?",
  Verification: "What did the test prove?",
  Delivery: "Which build reached this pilot?",
  Runtime: "What did the player receive?",
  Outcome: "What appeared first?",
  Quality: "Was SIB measured for this build?",
} as const;

type Lens = keyof typeof questions;
const controls = Object.entries(questions) as [Lens, string][];

const levels = [
  "Criterion",
  "Binding",
  "Build",
  "Release",
  "Launch",
  "Exposure",
  "Execution",
  "Effect",
  "First frame",
];
const outcomes = new Map<ProductActivation["outcome"], string>([
  ["violated", "Criterion violated"],
  ["matched", "Criterion met"],
  ["not_evaluated", "Outcome not evaluated"],
  ["unknown", "Outcome unknown"],
]);

function gapLabel(state: string | undefined) {
  if (state === "violated") return "Mismatch";
  if (state === "unavailable") return "Unavailable";
  return "First gap";
}

const seconds = (ms?: number) => (ms === undefined ? "Unknown" : `${ms / 1000} s`);
const short = (id: string) => id.replace(/^sha256:/, "").slice(0, 8);
const label = (value: string) => value.replaceAll("_", " ");

function Reading({
  lens,
  data,
  run,
}: Readonly<{
  lens: Lens;
  data: ProductProjection;
  run: ProductActivation;
}>) {
  switch (lens) {
    case "Intent":
      return (
        <>
          <p>
            The first visible frame of this video must be within ±{seconds(data.toleranceMS)} of the
            expected time, including both limits.
          </p>
          <p>
            Use the position remembered for this video in this session, including zero. Otherwise
            use the saved API position.
          </p>
          <p>
            Adopted rule · {data.pointer} · Target {seconds(run.expectedMS)}
          </p>
        </>
      );
    case "Implementation":
      return (
        <>
          <p>
            <code>{data.symbol}</code>
          </p>
          <p>
            Reviewed binding <code>{data.binding}</code> · source <code>{short(data.source)}</code>
          </p>
          <p>
            Build {run.configuration} · <code>{short(run.build)}</code>
          </p>
        </>
      );
    case "Verification":
      return (
        <>
          <p>
            <code>{run.verification.test}</code>
          </p>
          <p>
            {run.verification.status === "passed"
              ? `Test passed. The play argument was ${seconds(run.verification.inputMS)}.`
              : "No argument test result was collected for this build."}
          </p>
          <p>The test checks the command. It does not inspect the displayed frame.</p>
        </>
      );
    case "Delivery":
      return (
        <>
          <p>
            Installed <code>{short(run.installed)}</code> · Flag {run.enabled ? "on" : "off"} ·
            Exposure {run.availability}
          </p>
          <p>
            Window from {run.startMS} ms {run.endMS === undefined ? "onward" : `to ${run.endMS} ms`}{" "}
            after rollout began.
          </p>
          <p>Release and launch apply to this isolated pilot only.</p>
        </>
      );
    case "Runtime":
      return (
        <>
          <p>
            Decision <strong>{seconds(run.decisionMS)}</strong> · Play input{" "}
            <strong>{seconds(run.inputMS)}</strong>
          </p>
          <p>
            Execution {label(run.levels[6])} · Playback effect {label(run.levels[7])}
          </p>
          {run.decisionMS !== undefined && run.inputMS === undefined && (
            <p>The decision was recorded. The play command argument is missing.</p>
          )}
          {!run.operation && <p>No resume operation for {run.id}.</p>}
        </>
      );
    case "Outcome":
      return (
        <>
          <p>
            Expected{" "}
            <strong>
              {seconds(run.expectedMS)} ± {seconds(data.toleranceMS)}
            </strong>
            {run.sameVideo !== undefined &&
              (run.sameVideo ? " · Same video" : " · Different video")}
          </p>
          {run.firstMS === undefined && (
            <p>
              {run.availability === "unavailable"
                ? "The flag was off. Playback was unavailable."
                : `No first frame observed for ${run.id}.`}
            </p>
          )}
          {run.laterMS !== undefined && (
            <p>A later frame at {seconds(run.laterMS)} cannot replace the first frame.</p>
          )}
        </>
      );
    case "Quality": {
      const metric = run.quality;
      return metric.state === "measured" ? (
        <>
          <p>
            SIB count · <strong>{metric.value}</strong> measured
          </p>
          <p>
            {metric.scope} · {metric.coverage} coverage · {label(metric.collector)}
          </p>
        </>
      ) : (
        <>
          <p>SIB · Uncollected for this build.</p>
          {"incompatible" in metric && metric.incompatible && (
            <p>Build A’s measurement is incompatible with build B.</p>
          )}
        </>
      );
    }
  }
}

function Sources({ data, run }: Readonly<{ data: ProductProjection; run: ProductActivation }>) {
  const entries = {
    Criterion: data.criterion,
    Declaration: `${data.node} ${data.pointer}`,
    Revision: data.revision,
    "Node digest": data.nodeDigest,
    Passport: `${data.passport} @ ${data.version}`,
    "Passport digest": data.passportDigest,
    Binding: data.binding,
    Source: data.source,
    Symbol: data.symbol,
    "Symbol digest": data.symbolDigest,
    Test: run.verification.test,
    "Test digest": data.testDigest,
    Build: run.build,
    Installed: run.installed,
    Activation: run.id,
    Origin: `/activations/${data.activations.indexOf(run)}`,
    Attempt: run.attempt ?? "No attempt",
    Operation: run.operation ?? "No operation",
    Projection: data.projectionDigest,
    Policy: data.policy,
    "Policy digest": data.policyDigest,
    Authority: data.authority,
    Admission: data.admission,
    "Production coverage": data.productionCoverage,
  };
  return (
    <details className={styles.sources}>
      <summary>Sources and policy</summary>
      <dl>
        {Object.entries(entries).map(([key, value]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

type Props = {
  data: ProductProjection;
  initialLens?: Lens;
  proposedEdit?: string;
  initialActivation?: ProductActivation["id"];
};

export function ProductLenses({
  data,
  initialLens = "Outcome",
  proposedEdit,
  initialActivation = "B1",
}: Readonly<Props>) {
  const [[lens, question], selectLens] = useState(
    () => controls.find(([name]) => name === initialLens) ?? controls[5],
  );
  const [activation, setActivation] = useState<string>(initialActivation);
  const run = data.activations.find(({ id }) => id === activation);
  if (!run) return <p role="status">Activation unavailable.</p>;
  const gap = run.firstGap;
  const stage = gap && Number(gap.slice(1));

  return (
    <section className={styles.lenses} aria-label="Product lenses">
      <div className={styles.top}>
        <span>Resume position · {data.pointer}</span>
        <span>Rev {short(data.revision)}</span>
      </div>
      <div className={styles.scope}>
        <label>
          Activation
          <select value={activation} onChange={(event) => setActivation(event.currentTarget.value)}>
            {data.activations.map(({ id }) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </label>
        <span>
          {data.channel} · Build {run.configuration} · {run.operation ?? "No operation"}
        </span>
      </div>
      <div className={styles.controls} role="group" aria-label="Lens">
        {controls.map((control) => {
          const [name, hint] = control;
          return (
            <button
              type="button"
              key={name}
              aria-pressed={lens === name}
              title={hint}
              onClick={() => selectLens(control)}
            >
              {name}
            </button>
          );
        })}
      </div>
      <div aria-live="polite" aria-atomic="true">
        <dl className={styles.signal}>
          <div>
            <dt>Argument test</dt>
            <dd data-state={run.verification.status}>
              {run.verification.status === "passed" ? "Passed" : "Uncollected"}
            </dd>
          </div>
          <div>
            <dt>Play input</dt>
            <dd>{seconds(run.inputMS)}</dd>
          </div>
          <div>
            <dt>First frame</dt>
            <dd data-state={run.outcome}>{seconds(run.firstMS)}</dd>
          </div>
        </dl>
        <div className={styles.reading}>
          <h3>{question}</h3>
          <Reading lens={lens} data={data} run={run} />
          {lens === "Intent" && proposedEdit && (
            <p>
              <strong>Proposal only · </strong>
              {proposedEdit}
            </p>
          )}
        </div>
        <p className={styles.outcome}>
          <strong data-state={run.outcome}>{outcomes.get(run.outcome)}</strong>
          {stage !== undefined && (
            <span>
              {gapLabel(run.levels.at(stage))} · {gap} {levels.at(stage)}
            </span>
          )}
        </p>
      </div>
      <div className={styles.footer}>
        <p>
          Declared without results · <code>{data.unverified[0]}</code>
        </p>
        <p>Provider reported · Admission {label(data.admission)}</p>
        <Sources key={run.id} data={data} run={run} />
      </div>
    </section>
  );
}
