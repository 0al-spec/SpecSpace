import { createHash } from "node:crypto";
import {
  closeSync,
  constants,
  fstatSync,
  lstatSync,
  openSync,
  readSync,
  realpathSync,
} from "node:fs";
import { isAbsolute, relative, resolve, sep } from "node:path";
import type { Plugin, ResolvedConfig } from "vite";
import { parseProductProjection } from "../src/entities/player-rollout/model/projection";

const moduleName = "virtual:specspace-product-lens";
const byteLimit = 16 * 1024;
type Settings = Pick<ResolvedConfig, "command" | "mode" | "isProduction" | "root"> & {
  server: Pick<ResolvedConfig["server"], "host" | "middlewareMode">;
};

// Capture one immutable projection for this dev session. Do not expose its file
// name to Vite's watcher, browser modules, error messages or source maps.
function readProjection(file: string, pin: string, root: string) {
  if (!isAbsolute(file) || !/^[a-f0-9]{64}$/.test(pin)) return null;
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- The checkout is the parent of Vite's own root.
  const checkout = realpathSync(resolve(root, ".."));
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- Resolve the operator's absolute path to reject aliases.
  const canonical = realpathSync(file);
  if (canonical !== file) return null;
  const fromCheckout = relative(checkout, canonical);
  if (!fromCheckout.startsWith(".." + sep)) return null;
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- Only a regular file outside the checkout may be opened.
  if (!lstatSync(file).isFile()) return null;
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- No links, read only. Check the opened descriptor and digest before parsing.
  const fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile() || stat.nlink !== 1 || stat.size <= 0 || stat.size > byteLimit) return null;
    const buffer = Buffer.alloc(stat.size + 1);
    if (readSync(fd, buffer) !== stat.size) return null;
    const bytes = buffer.subarray(0, stat.size);
    if (createHash("sha256").update(bytes).digest("hex") !== pin) return null;
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    const input: unknown = JSON.parse(text);
    const projection = parseProductProjection(input);
    if (!projection) return null;
    // All permitted strings are closed literals or restricted identifiers.
    // Every object member therefore contributes exactly one separator after
    // removing quoted strings, including members shadowed by JSON.parse.
    const countKeys = (json: string) =>
      json.match(/"(?:[^"\\]|\\.)*"|:/g)?.filter((item) => item === ":").length;
    return countKeys(text) === countKeys(JSON.stringify(projection)) ? projection : null;
  } finally {
    closeSync(fd);
  }
}

export function pilotModule(config: Settings, env: NodeJS.ProcessEnv): string {
  const host = config.server.host ?? "localhost";
  if (
    config.command !== "serve" ||
    config.mode !== "development" ||
    config.isProduction ||
    config.server.middlewareMode ||
    !["127.0.0.1", "::1", "localhost"].includes(String(host))
  ) {
    return "export default null;";
  }
  const { SPECSPACE_LENSES_FILE: file, SPECSPACE_LENSES_SHA256: pin } = env;
  if (file === undefined && pin === undefined) return "export default null;";
  if (file && pin) {
    try {
      const safe = readProjection(file, pin, config.root);
      if (safe) return `export default ${JSON.stringify(safe)};`;
    } catch {
      // The graph remains usable. File names and parser diagnostics stay local.
    }
  }
  return "export default false;";
}

export function productLens() {
  let snapshot: (() => string) | undefined;
  return {
    name: "specspace-local-product-lens",
    config(_, { command, mode, isPreview }) {
      // A caller can explicitly set NODE_ENV=development for a build. Gate the
      // synthetic gallery on the Vite command independently of import.meta.env.DEV.
      return {
        define: {
          "import.meta.env.SPECSPACE_PILOT_DEV":
            command === "serve" && mode === "development" && !isPreview,
        },
      };
    },
    configResolved() {
      snapshot = undefined;
    },
    configureServer({ config, httpServer }) {
      // Check the real binding even if a Vite instance is restarted with the
      // same plugin. Builds, previews and middleware never get this callback.
      snapshot = undefined;
      if (!httpServer) return;
      let source: string | undefined;
      snapshot = () => {
        const address = httpServer.address();
        if (
          !address ||
          typeof address === "string" ||
          !["127.0.0.1", "::1"].includes(address.address)
        ) {
          return "export default null;";
        }
        source ??= pilotModule(config, process.env);
        return source;
      };
    },
    resolveId(this: void, id: string) {
      if (id === moduleName) return "\0" + moduleName;
    },
    load(this: void, id: string) {
      if (id === "\0" + moduleName) return snapshot?.() ?? "export default null;";
    },
  } satisfies Plugin;
}
