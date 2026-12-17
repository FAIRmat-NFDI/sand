// The page's modules import only what the other one exports, and never in
// a circle. A name that is missing stops the whole page script.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const STATIC = fileURLToPath(new URL("../../src/sand/apis/static/", import.meta.url));
const IMPORT = /^import\s+(?:\{([^}]*)\}\s+from\s+)?"([^"]+)";/gm;
const EXPORT = /^export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+(\w+)/gm;

const modules = new Map(); // path -> {imports: [{names, from}], exports: Set}
for (const name of readdirSync(STATIC, { recursive: true }).filter((n) => n.endsWith(".js"))) {
  const path = join(STATIC, name);
  const text = readFileSync(path, "utf8");
  const imports = [...text.matchAll(IMPORT)].map(([, names = "", from]) => ({
    names: names.split(",").map((n) => n.trim().split(/\s+as\s+/)[0]).filter(Boolean),
    from: join(dirname(path), from),
  }));
  // an import written another way would not be checked
  assert.equal(imports.length, [...text.matchAll(/^import\b/gm)].length, name);
  modules.set(path, { imports, exports: new Set([...text.matchAll(EXPORT)].map((m) => m[1])) });
}

test("every imported name is exported", () => {
  for (const [path, { imports }] of modules) {
    for (const { names, from } of imports) {
      const missing = names.filter((n) => !modules.get(from)?.exports.has(n));
      assert.deepEqual(missing, [], relative(STATIC, path) + " from " + relative(STATIC, from));
    }
  }
});

test("no module imports itself through others", () => {
  const done = new Set();
  const visit = (path, above) => {
    assert.ok(!above.includes(path), [...above, path].map((p) => relative(STATIC, p)).join(" -> "));
    if (done.has(path)) return;
    for (const { from } of modules.get(path).imports) visit(from, [...above, path]);
    done.add(path);
  };
  for (const path of modules.keys()) visit(path, []);
});
