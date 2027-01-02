# Product lenses and runtime inspector

**Status** · Proposed for the spec graph and its existing inspector.

## What a reviewer should be able to do

Select “Choose the first available route”. The response says “coast”. Switch from **Runtime** to **Conformance**. The selected node stays under the pointer. The inspector shows that the response builder received “valley” even though both the original choice and the response say “coast”. Follow an optional trace or inspect the verifier's finding locally. Return to the same node, filter, zoom and arrangement.

A second reviewer using Supervisor should see the same operation, scope, finding and limitations. A green test, a completed request and an admitted observation answer different questions.

## Origin and design dependencies

In SpecDraft sketch `speclink` at revision `334133eb294142dca5f7da234bcc1363`, the operator described multiple lenses on one product, called out SIB and supported the inspector direction. The notes `product-lenses`, `lens-sib`, `lens-inspector-feedback` and `lens-request` retain that intent. The proposed interaction and states below are agent design choices under `lens-ui`.

- [Product Graph Lenses, SG-RFC-0244](https://github.com/0al-spec/SpecGraph/pull/970) owns the proposed read contract for people and agents.
- [Runtime evidence for a criterion, SG-RFC-0245](https://github.com/0al-spec/SpecGraph/pull/971) owns the scoped join and proposed projection.
- [SpecLinkOpenTelemetry](https://github.com/0al-spec/SpecLink/pull/8) proposes optional diagnostics alongside independent evidence.

The [earlier viewer](../viewer/app/src/specLens.ts) already styles Health, Implementation and Evidence via [SpecLensMode](../viewer/app/src/types.ts). Preserve those meanings. The current [Graphspace inspector](../graphspace/src/widgets/spec-inspector/ui/SpecInspector.tsx) presents Acceptance, [Scenarios](SPEC_NODE_SCENARIOS_PRD.md) and Acceptance evidence. Authored examples, existing evidence badges and agent enforcement checks have their own sources. None establishes product usage.

## Local M15 pilot

The read-only inspector follows [SpecLink 0052](https://github.com/0al-spec/SpecLink/blob/3279a9a0637d50f0dbb1f3e3d24fe4b4ce3cfba8/.specgraph-workspace/specs/nodes/SPECLINK-SPEC-0052.yaml)
at `/acceptance/0` across two builds and a rollback. [0061](https://github.com/0al-spec/SpecLink/blob/6410120683996709c126d11c5a16552777c83239/.specgraph-workspace/specs/nodes/SPECLINK-SPEC-0061.yaml)
defines this exercise. The broader graph and toolbar changes below remain proposed.

Follow the [SpecLink collection and inspection guide](https://github.com/0al-spec/SpecLink/blob/80be0e9385e41993bf68203cf7763a2371cf0281/Experiments/DeliveryLevels/Lenses.md).
Use Vite development mode on localhost only. Set `SPECSPACE_LENSES_FILE` to
the absolute path of the original regular `lenses.json` outside the checkout
(up to 16 KiB, no links). Set `SPECSPACE_LENSES_SHA256` to the SHA-256 of
those exact bytes as 64 lowercase hex digits. Restart Vite to change snapshots.
A missing or mismatched node digest leaves the reading unavailable.

Select `SPECLINK-SPEC-0052` and start at B1. **Intent** and **Implementation**
connect the promise to the source. **Verification** checks the play argument.
Compare **Delivery**, **Runtime** and **Outcome** to see how a passing 42 s
argument test can coexist with a first frame at zero. Switch to A2 and
compare its operation in **Sources and policy** with the same projection's
agent reading. **Quality** leaves live SIB uncollected. A measured zero
and an incompatible snapshot are separate catalog cases.

The pilot adds no public endpoint or production UI. Findings remain
`provider_reported`. Admission and production coverage stay `not_evaluated`.

## One graph, several questions

Add one **Lens** selector with a default that preserves the current view. List only questions declared for the workspace and supported by the host. Keep **SIB**, **Runtime** and **Conformance** discoverable when declared but missing inputs, with an explanation. Adding a descriptor for an existing reader should require no new toolbar button or graph schema. Start with one active lens.

| Selection   | On the graph                                           | In the inspector                                              |
| ----------- | ------------------------------------------------------ | ------------------------------------------------------------- |
| Default     | Current graph styles                                   | Current spec detail                                           |
| SIB         | Show scoped balance only where attributed              | Pack, phase, value, source, missing inputs and authority      |
| Runtime     | Observed operations and coverage for the chosen period | Build, environment, window, last observation and runs         |
| Conformance | Distinguish a mismatch from missing evidence           | One criterion, expected value, observed handoff and admission |

A lens controls interpretation. Filters control visibility. Layout controls positions. Preserve the current selection, pinned positions, pan, zoom, edge routing, filter, navigation history and open inspector context on a lens switch. Switching lenses must not call layout, fit the graph, change the active workspace or implicitly start a run. Keep the visible scope explicit if a filter hides the selected subject. A change of workspace or revision must re-resolve identity before showing a result.

Use the existing design system for tokens, labels and focus. Pair color with a word or symbol and a text explanation. Preserve the meaning of relationship styles. Draw an edge measurement only with direct attribution. Never infer traffic from the adjoining nodes. In a narrow inspector show the finding before diagnostics. Make selection and return usable by keyboard.

## Runtime in the inspector

Place a read-only **Runtime** section next to the existing acceptance sections. Keep the authored criterion visible when its projection is absent. The following is synthetic review copy for a future fixture with an explicit, reviewed binding.

```text
DEMO-SPEC-0001   /acceptance/0   First open road
Run A            observed_use    Consumer input differs

Chosen route       coast
Received as input  valley         expected coast
Returned route     coast

Provider reported · Admission not evaluated
View finding       Trace unavailable
```

1. Choose a revision-bound criterion. Show the declaration revision separately from the observed build and execution revision. Show which claim is covered. The current example passport combines choice and unchanged inputs. Without a reviewed pointer mapping show **Missing binding**. Never apply a selection verdict to the unchanged-input criterion.
2. Select a retained run and operation explicitly when several match. Show retries and contradictory results. Retain the exact source and policy version for a historical finding. Display present ability to recheck independently.
3. Show decision, actual consumer input, output and the first disagreement or missing source. An explicit no-route result is valid data. A missing return event is a gap. For a stale Supervisor preview show “Release withheld” only with the expected refusal and zero released bytes. Never claim an agent ran.
4. Offer **View finding** for available evidence. Enable **Open trace** only for an authorized, resolved operation link. Use configured destinations and opaque locators. Suppress raw prompts, file paths, journal contents, arbitrary URLs and access tokens. A diagnostic outage leaves the local finding readable.

## SIB and uncertainty

Use the [metric-pack contract](https://github.com/0al-spec/SpecGraph/blob/a7531de82c0fd30160fd0c08c6c3cb76497c21b1/docs/metric_pack_viewer_contract.md). Display a workspace-level `sib` value once in the workspace summary. A node without a scoped value shows “No node measurement”. For `sib_full` show an unavailable pre-implementation estimate with its missing inputs. For `sib_economic_observability` distinguish measured usage, monetary estimates and proxies. Retain the producer's unit, draft status and authority. No client scoring, thresholds or inferred specification defects.

Keep the RFC 0244 availability state separate from the outcome. A mismatch can be fully observed. An unavailable source provides no count. Display zero only with a complete measured population for the selected scope and period. Partial observations show the known subset and a coverage note. Stale data retains its historical label. Invalid joins disable misleading drill-downs. Unknown statuses stay neutral. Totals may cover a different population from the filtered visible graph.

## Delivery and checks

SpecGraph supplies versioned projections. A future workspace-scoped SpecSpace API reads explicitly published references with their integrity and access constraints. Graphspace adapts that payload once for both the canvas and the inspector. Associate late responses with workspace, revision, subject, lens version, source snapshot, environment and window. Discard superseded responses. The ordinary graph remains available offline. No browser access to the collector or the filesystem is required.

- Start with synthetic UI catalog fixtures for each state. Exercise keyboard, text alternatives, narrow width and independent section failures before connecting the canvas.
- In All / Dagre / Core / Curve, move one node, pan and select a criterion. Cycle through the three lenses and back. Compare node coordinates, selection, viewport, filter and history.
- Replay Run A and a second consistent run. Hide the trace, remove a journal, provide only a workspace SIB value and delay an older response. Compare the same pinned rows with Supervisor. No silent success or node-level extrapolation.
- Review a local route capture before repeating with the isolated Supervisor. Live telemetry, public publication, automatic policy changes and a new trace viewer remain outside this proposal.
