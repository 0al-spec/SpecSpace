import { describe, expect, it } from "vitest";
import { resolveWorkspaceLauncherItems } from "./workspace-catalog";
import { resolveWorkspaceRoute, SPECGRAPH_BOOTSTRAP_WORKSPACE } from "./workspace-route";

describe("workspace launcher catalog", () => {
  it("discovers Zeusus on the home route and uses the catalog display name", () => {
    const items = resolveWorkspaceLauncherItems(SPECGRAPH_BOOTSTRAP_WORKSPACE, {
      workspaces: [
        { id: "zeusus", route: "/zeusus", display_name: "Zeusus" },
        { id: "other", route: "https://example.org", display_name: "Other" },
        { id: "wrong-id", route: "/wrong-route", display_name: "Mismatch" },
      ],
    });
    expect(items.map(({ id, route }) => [id, route])).toEqual([
      ["specgraph-bootstrap", "/"],
      ["team-decision-log", "/team-decision-log"],
      ["zeusus", "/zeusus"],
    ]);
    expect(items[2].displayName).toBe("Zeusus");
  });

  it("retains built-ins and the active workspace when the catalog is unavailable", () => {
    const { workspace } = resolveWorkspaceRoute("/zeusus");
    expect(resolveWorkspaceLauncherItems(workspace, null).map(({ id }) => id)).toEqual([
      "specgraph-bootstrap",
      "team-decision-log",
      "zeusus",
    ]);
  });
});
