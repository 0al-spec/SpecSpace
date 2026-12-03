# Authored scenarios in the spec-node inspector

**Status** · Proposed

## User outcome

When a reviewer selects a spec node, they can read its authored behavior examples in a **Scenarios** section of the existing inspector. The section shows the scenario ID, title and ordered steps for native SpecGraph scenarios. A node whose scenarios live in a linked Gherkin document can show an explicitly published preview of the authored block in the same section.

The pilot uses a workout diary camera specification, represented by the synthetic node `app.workout_example.camera_capture`. A reviewer should be able to read the photo and video acceptance scenarios from the node without opening YAML, navigating away, or interpreting an execution badge. The app behavior and its implementation status are outside the viewer's responsibility.

## Current behavior

SpecSpace fetches selected-node detail from `GET /api/v1/spec-nodes/{id}`. The response contains the raw node in `data`. The inspector builds sections for fields including scope, acceptance and acceptance evidence, and exposes the raw specification under a disclosure. The API has no scenario projection, and the inspector has no dedicated scenario section. [SpecSpace API](SPECSPACE_API_V1.md) · [Inspector](../graphspace/src/widgets/spec-inspector/ui/SpecInspector.tsx)

SpecGraph's explicit native loader was adopted in `SG-SPEC-0070`. It validates `specification.bdd_scenarios` under the explicitly selected `bdd_scenarios_v1` profile. SG-RFC-0223 also proposes a broader Gherkin exchange contract. Its first proposed exchange profile covers English ordinary scenarios and excludes localized dialects and scenario outlines. [RFC 0223](https://github.com/0al-spec/SpecGraph/blob/main/docs/proposals/0223_bdd_scenario_contract_and_gherkin_exchange.md) · [Native loader adoption](https://github.com/0al-spec/SpecGraph/blob/main/docs/reviews/0223_native_bdd_contract_adoption.md)

The camera pilot uses a portable BoundarySpec. Its photo and video scenarios are in a linked Markdown Gherkin block that uses Russian keywords, explicit tags and scenario outlines. The renderer needs a scenario projection to show the linked text.

## Ownership and source selection

| Owner                           | Responsibility                                                                                                                                                                                                                                                                                                   |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| SpecGraph                       | Owns native scenario semantics, validation and identity. A SpecGraph producer calls the existing explicit-profile loader on source bytes and publishes a versioned read projection and representative fixtures. SpecSpace consumes the results without translating the raw YAML into a second scenario contract. |
| BoundarySpec workspace producer | Owns publication of an explicitly selected documentation preview for a selected node. The producer binds the node and its explicitly selected documentation reference to the same workspace snapshot. The BoundarySpec and linked Markdown stay the authoring sources.                                           |
| SpecSpace                       | Owns node-detail delivery, transport validation, request scoping and the inspector UI. The provider reuses the selected workspace's published projection. The UI renders authored text and producer findings.                                                                                                    |
| Product repository              | Owns scenario wording, explicit IDs, criteria, execution bindings and any test evidence.                                                                                                                                                                                                                         |

For a native node, the projection preserves the author's ID, optional title, scenario order and exact step strings in authored order, including repetitions. SpecGraph's identity and reference rules stay in RFC 0223 and the adopted loader contract. For rendering, SpecSpace scopes the local ID to the selected workspace and node. A title edit or list reorder keeps the same scenario identity. A missing title falls back to the authored ID.

For a BoundarySpec documentation preview, the publisher selects one existing documentation evidence ID for that node. The first slice accepts a Markdown document containing exactly one fenced block labeled `gherkin`. It extracts the block body in source order and publishes it as UTF-8 text with source provenance. The preview preserves dialect directives, tags, titles, steps and example tables. It leaves the author's IDs visible as tags and assigns no structured IDs or counts to that text. The documentation preview is a read projection. Gherkin parsing, normalization, exchange and scenario-outline expansion would require a separate producer contract.

The publisher explicitly chooses the source for each supported node kind. Native declarations keep native validation and findings even when the node also links documentation. A workspace that offers a documentation preview names the evidence reference explicitly. The publisher resolves that reference within the selected, configured workspace snapshot and enforces workspace containment after path resolution. An out-of-scope path, remote URL, missing source, ambiguous block selection or source mismatch produces a bounded diagnostic. The HTTP request carries the existing workspace and node selectors. Browser code receives the published payload and performs no scenario-source requests.

## Node-detail read model

Add optional `scenario_projection` alongside `node_id` and `data` in the existing v1 detail response. The graph summary and raw `data` retain their existing shape. The new block carries `schema_version: "spec_node_scenarios/v1"` and one state.

| State         | Additional fields                                 | Meaning                                                                                                      |
| ------------- | ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `absent`      | —                                                 | A supported producer checked the node and found no authored scenario source.                                 |
| `empty`       | `source`                                          | The native source explicitly declares an empty list.                                                         |
| `present`     | `source` and either `native` or `gherkin_preview` | Exactly one displayable representation with content.                                                         |
| `unavailable` | `finding.code`                                    | A configured input could not be read, no longer matches the selected snapshot, or exceeds the payload limit. |
| `invalid`     | `finding.code`                                    | The selected source has an invalid native container, duplicate ID, or invalid documentation selection.       |

A `native` value is an ordered nonempty array of `{ id, scenario?, steps }` entries. `steps` is an ordered nonempty string array. A `gherkin_preview` value is the nonempty block body as a string. The transport parser checks that the representation matches the source kind. A finding contains a safe, documented code and carries no source text. Invalid native entries invalidate the scenario block. Consumers render no partial list or inferred count.

`source` contains `kind` (`specgraph_native` or `linked_gherkin`), a display-safe `ref`, and `sha256` of the exact source bytes. The reference identifies the native container or the declared documentation evidence ID. A safe immutable `revision` may be included when available. This digest pins the source, while RFC 0223 owns any normalized scenario digest. The producer and provider check workspace, node and snapshot binding before projection delivery. Cached results are scoped to the workspace, node and source revision or digest.

For example, a successful native projection could contain the following synthetic declaration.

```json
{
  "schema_version": "spec_node_scenarios/v1",
  "state": "present",
  "source": {
    "kind": "specgraph_native",
    "ref": "specification.bdd_scenarios",
    "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  },
  "native": [
    {
      "id": "DRAFT-01",
      "scenario": "Reopen a saved draft",
      "steps": [
        "Given a saved draft",
        "When the reviewer opens it",
        "Then the saved text is visible"
      ]
    }
  ]
}
```

Use a proposed 64 KiB UTF-8 cap on the serialized projection and a 256 KiB UTF-8 limit on the Markdown read before extracting a preview. Report an oversized projection as `unavailable` with code `size_limit`. A preview that fits preserves the complete block body. Publish scenario content only under the same access policy as the selected node, with explicit inclusion of the linked document. The response carries neither the entire Markdown file nor host-local paths.

The optional block can roll out per provider. Older responses and explicit absence omit the section. Unsupported versions or malformed optional blocks produce a local **Scenarios unavailable** state without invalidating the rest of node detail. Keep the existing response ID invariant and reject stale detail on node or workspace changes. [Detail schema](../graphspace/src/shared/spec-graph-contract/schemas/spec-node-detail.ts) · [Detail parser](../graphspace/src/shared/spec-graph-contract/parsers/parse-spec-node-detail.ts) · [Provider](../viewer/specspace_provider.py)

## Inspector behavior

Place **Scenarios** near **Acceptance**, before **Acceptance evidence**, using the inspector's existing headings and spacing. Show the authored origin as **SpecGraph BDD** or **Linked Gherkin**. Native entries show the ID and title above an ordered list of steps. Show the linked preview as selectable, preformatted plain text, with line breaks and indentation preserved. Text uses ordinary escaping and never passes through rich Markdown or HTML rendering.

The first two camera scenarios are immediately readable in the preview. The preview starts expanded. Use a standard disclosure for collapse, with keyboard focus and an announced expanded state. Use semantic headings and ordered lists, a visible keyboard focus ring and text labels for findings. Long Unicode titles and step text wrap in narrow panes. Preserve table text and keep any horizontal overflow local to the preview. Authors' wording remains in its original language.

Show **No scenarios declared** for explicit empty input and a short reason for a known unavailable or invalid source. Use the existing node-detail loading and error states while the detail request is in flight or fails. The Scenarios section has no pass/fail badge. Scenario contents and counts contribute no acceptance evidence, readiness signals, or execution results.

## Pilot and verification

1. **Publish producer fixtures.** Pin one native fixture and the camera pilot source snapshot. For the camera fixture, select its `camera_scenarios` documentation reference in the producer's workspace binding. Keep the camera BoundarySpec and its Markdown as the sole authored sources. Commit synthetic fixtures for public verification.
2. **Build the SpecSpace consumer.** Validate the optional block independently of raw node data. Exercise realistic cases in `/dev/ui-catalog`, then use the detail endpoint and existing inspector entry point.
3. **Open the camera node in the pilot workspace.** Compare the on-screen authored block against the same pinned document. Verify photo `CAMERA-01` precedes video `CAMERA-02`, both show the complete ordered steps, and later outline examples and Russian keywords survive. Capture desktop and narrow-pane screenshots of the inspector.

| Verification                        | Observable outcome                                                                                                                                                                                                                              |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Native identity and ordering        | The same ID survives a renamed title and scenario reorder. The rendered order follows the producer and repeated steps appear in their original positions. An optional missing title displays the ID.                                            |
| Old, empty and unsupported payloads | Old node-detail fixtures render as before. An explicit empty native list has its own message. An unknown version or malformed optional block leaves the remaining inspector usable and reports scenario unavailability.                         |
| Invalid source                      | Duplicate IDs, invalid native fields, an out-of-scope reference, multiple Gherkin fences and oversized content produce the expected finding without showing partial scenarios.                                                                  |
| Camera pilot fidelity               | Both tagged cases and the remaining block match the pinned source. The browser makes the existing node-detail request and no direct request for the linked document.                                                                            |
| Workspace and snapshot isolation    | Two workspaces can use the same node ID. Change node or workspace while a response is pending, and verify that the inspector only shows matching current detail. A stale source binding cannot display a former preview under the current node. |
| Accessibility and text handling     | Keyboard navigation reaches any disclosure. Screen readers expose the section and native step list. Long lines and example tables work in a narrow pane. Text resembling markup displays literally.                                             |
| Evidence boundary                   | Acceptance counts, evidence, lifecycle and readiness indicators are identical before and after scenario projection.                                                                                                                             |

These checks verify what a reviewer can read. Execution of the camera scenarios and future Gherkin exchange remain separate.

## Delivery

Track the consumer work in the [Product Workspace workplan](../SPECS/IDEA_TO_SPEC_PRODUCT_WORKSPACE_WORKPLAN.md). Link the producer projection and fixture work to RFC 0223's viewer follow-up, using its existing native contract and leaving Gherkin exchange adoption to its own review. Merge the producer contract and fixtures before enabling the matching SpecSpace provider projection. Update the SpecSpace v1 API documentation together with the endpoint, parser and fixtures.

The read-only documentation preview keeps the author's language and rich Gherkin constructs intact. Its text presentation gives reviewers immediate access at the cost of per-scenario controls and normalized cross-source search. The native projection provides structured controls where the producer has a validated shape. Keeping scenario text in the selected node's detail response limits graph payload growth and avoids a new browser fetch surface.
