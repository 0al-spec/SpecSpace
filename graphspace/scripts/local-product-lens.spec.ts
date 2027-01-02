import { createHash } from "node:crypto";
import {
  linkSync,
  mkdirSync,
  mkdtempSync,
  realpathSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { build, type ViteDevServer } from "vite";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sampleProjection, measuredProjection } from "../src/entities/player-rollout";
import { pilotModule, productLens } from "./local-product-lens";

let work: string;
let root: string;

function prepared(text = JSON.stringify(sampleProjection()), filename = join(work, "input.json")) {
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- All test files are children of the per-test temporary directory.
  writeFileSync(filename, text);
  return {
    SPECSPACE_LENSES_FILE: filename,
    SPECSPACE_LENSES_SHA256: createHash("sha256").update(text).digest("hex"),
  };
}

const development = () => ({
  root,
  mode: "development",
  command: "serve" as const,
  isProduction: false,
  server: { host: "127.0.0.1", middlewareMode: false as const },
});

beforeEach(() => {
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- Resolve the OS temporary directory before creating the sandbox.
  work = mkdtempSync(join(realpathSync(tmpdir()), "m15-"));
  root = join(work, "checkout", "graphspace");
  // eslint-disable-next-line security/detect-non-literal-fs-filename -- This is a fresh checkout stub under mkdtemp.
  mkdirSync(root, { recursive: true });
});

afterEach(() => {
  vi.unstubAllEnvs();
  rmSync(work, { recursive: true, force: true });
});

describe("local Vite lens module", () => {
  it("selects one snapshot only while the server is bound to loopback", () => {
    const env = prepared();
    for (const [key, value] of Object.entries(env)) vi.stubEnv(key, value);
    let host: string | null = null;
    const httpServer = { address: () => host && { address: host } };
    const plugin = productLens();
    const server = { config: development(), httpServer } as unknown as ViteDevServer;
    const id = plugin.resolveId("virtual:specspace-product-lens");
    if (!id) throw new Error("missing virtual projection module");
    plugin.configureServer(server);
    expect(plugin.load(id)).toBe("export default null;");
    host = "0.0.0.0";
    expect(plugin.load(id)).toBe("export default null;");
    host = "127.0.0.1";
    const result = plugin.load(id);
    expect(result).toContain(sampleProjection().projectionDigest);
    prepared("bad replacement");
    expect(plugin.load(id)).toBe(result);
    host = "::";
    expect(plugin.load(id)).toBe("export default null;");
    plugin.configResolved();
    host = "127.0.0.1";
    expect(plugin.load(id)).toBe("export default null;");
  });

  it("serves only the parsed projection when selected and pinned", () => {
    const options = development();
    const sample = sampleProjection();
    const env = prepared(JSON.stringify(sample, null, 2));
    expect(pilotModule(options, {})).toBe("export default null;");
    const source = pilotModule(options, env);
    expect(JSON.parse(source.slice("export default ".length, -1))).toEqual(sample);
    expect(pilotModule(options, { ...env, SPECSPACE_LENSES_SHA256: "a".repeat(64) })).toBe(
      "export default false;",
    );
    expect(pilotModule(options, { SPECSPACE_LENSES_SHA256: env.SPECSPACE_LENSES_SHA256 })).toBe(
      "export default false;",
    );
    expect(pilotModule(options, { SPECSPACE_LENSES_FILE: env.SPECSPACE_LENSES_FILE })).toBe(
      "export default false;",
    );
    prepared(JSON.stringify(measuredProjection()));
    expect(pilotModule(options, env)).toBe("export default false;");
  });

  it("keeps unavailable graphs usable without printing paths or input fields", () => {
    const raw = JSON.stringify(sampleProjection());
    for (const text of [
      "private-log",
      raw + " ".repeat(16_384),
      JSON.stringify(measuredProjection()),
      raw.replace("{", '{"policy":"private-log",'),
      raw.replace('"metric":', '"session":"private-log","metric":'),
    ]) {
      expect(pilotModule(development(), prepared(text))).toBe("export default false;");
    }
  });

  it("rejects paths in the checkout, aliases, non-files and relative paths", () => {
    const env = prepared();
    const link = join(work, "alias.json");
    // eslint-disable-next-line security/detect-non-literal-fs-filename -- Both names belong to this test's private fixture directory.
    symlinkSync(env.SPECSPACE_LENSES_FILE, link);
    const internal = prepared(undefined, join(root, "..", "lenses.json"));
    expect(pilotModule(development(), internal)).toBe("export default false;");
    for (const file of ["../input.json", link, work, join(work, "missing.json")]) {
      expect(pilotModule(development(), { ...env, SPECSPACE_LENSES_FILE: file })).toBe(
        "export default false;",
      );
    }
    // eslint-disable-next-line security/detect-non-literal-fs-filename -- Hard-link only the test's freshly created input.
    linkSync(env.SPECSPACE_LENSES_FILE, join(work, "hardlink"));
    expect(pilotModule(development(), env)).toBe("export default false;");
  });

  it("is inert outside a loopback dev server even with valid environment pins", () => {
    const options = development();
    const env = prepared();
    for (const changes of [
      { command: "build" as const },
      { mode: "production" },
      { isProduction: true },
      { server: { host: "0.0.0.0", middlewareMode: false } },
      { server: { host: true, middlewareMode: false } },
      { server: { host: "127.0.0.1", middlewareMode: true } },
    ]) {
      expect(pilotModule({ ...options, ...changes }, env)).toBe("export default null;");
    }
  });

  it("omits the pinned file even for vite build --mode development", async () => {
    const env = prepared();
    for (const [key, value] of Object.entries(env)) vi.stubEnv(key, value);
    const entry = join(root, "entry.js");
    const entity = join(process.cwd(), "src", "entities", "player-rollout", "index.ts");
    prepared(
      'import {pilotProjection, sampleProjection} from "test-entry";' +
        "console.log(import.meta.env.SPECSPACE_PILOT_DEV ? sampleProjection() : pilotProjection);",
      entry,
    );
    const output = await build({
      root,
      logLevel: "silent",
      configFile: false,
      mode: "development",
      plugins: [productLens()],
      resolve: { alias: { "test-entry": entity } },
      build: { write: false, sourcemap: true, rollupOptions: { input: entry } },
    });
    const serialized = JSON.stringify(output);
    expect(serialized).toContain("console.log(null)");
    const sample = sampleProjection();
    expect(serialized).not.toContain(sample.projectionDigest);
    expect(serialized).not.toContain(sample.revision);
    expect(serialized).not.toContain(sample.criterion);
    expect(serialized).not.toContain(sample.activations[3].verification.test);
    expect(serialized).not.toContain("SPECSPACE_LENSES_FILE");
    expect(serialized).not.toContain(env.SPECSPACE_LENSES_FILE);
    expect(serialized).not.toContain(env.SPECSPACE_LENSES_SHA256);
  });
});
