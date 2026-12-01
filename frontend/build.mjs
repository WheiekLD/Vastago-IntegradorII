import { build } from "esbuild";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
mkdirSync("../backend/static", { recursive: true });
await build({
  entryPoints: ["src/main.jsx"], bundle: true, minify: true, sourcemap: false,
  outdir: "../backend/static", loader: { ".jsx": "jsx", ".js": "jsx" },
  define: { "process.env.NODE_ENV": '"production"' }, entryNames: "bundle",
});
const versioned = name => `/${name}?v=${createHash("sha256").update(readFileSync(`../backend/static/${name}`)).digest("hex").slice(0, 16)}`;
const html = readFileSync("public/index.html", "utf8")
  .replaceAll("/bundle.js", versioned("bundle.js"))
  .replaceAll("/bundle.css", versioned("bundle.css"));
writeFileSync("../backend/static/index.html", html);
console.log("Frontend compilado en backend/static/");
