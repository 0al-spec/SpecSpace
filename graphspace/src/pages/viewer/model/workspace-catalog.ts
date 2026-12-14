import {
  resolveWorkspaceRoute,
  SPECSPACE_WORKSPACES,
  type SpecSpaceWorkspace,
} from "./workspace-route";

export function resolveWorkspaceLauncherItems(
  current: SpecSpaceWorkspace,
  catalog: unknown,
): SpecSpaceWorkspace[] {
  const byId = new Map<string, SpecSpaceWorkspace>(
    SPECSPACE_WORKSPACES.map((workspace) => [workspace.id, workspace]),
  );
  if (
    catalog &&
    typeof catalog === "object" &&
    "workspaces" in catalog &&
    Array.isArray(catalog.workspaces)
  ) {
    const entries: unknown[] = catalog.workspaces;
    for (const entry of entries) {
      if (
        !entry ||
        typeof entry !== "object" ||
        !("route" in entry) ||
        !("id" in entry) ||
        !("display_name" in entry) ||
        typeof entry.route !== "string" ||
        typeof entry.display_name !== "string" ||
        !entry.display_name.trim()
      )
        continue;
      const { workspace } = resolveWorkspaceRoute(entry.route);
      if (workspace.id !== entry.id || workspace.route !== entry.route) continue;
      byId.set(workspace.id, {
        ...workspace,
        displayName: entry.display_name.trim(),
      });
    }
  }
  if (!byId.has(current.id)) byId.set(current.id, current);
  return [...byId.values()];
}
