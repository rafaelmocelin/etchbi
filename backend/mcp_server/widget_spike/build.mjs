import { build } from "esbuild";
import { writeFile } from "node:fs/promises";
import path from "node:path";

const frontend = path.resolve("../../../frontend");
const bundle = await build({
  entryPoints: ["app.tsx"],
  bundle: true,
  write: false,
  minify: true,
  jsx: "automatic",
  alias: {
    "@": path.join(frontend, "src"),
    react: path.join(frontend, "node_modules/react"),
    "react-dom": path.join(frontend, "node_modules/react-dom"),
  },
  define: { "process.env.NODE_ENV": '"production"' },
});
const css = await build({
  stdin: {
    contents: '@import "./tokens.css"; @import "./widgets.css";',
    resolveDir: path.join(frontend, "src/styles"),
    loader: "css",
  },
  plugins: [
    {
      name: "etchbi-fonts",
      setup(builder) {
        builder.onResolve({ filter: /^\/fonts\// }, ({ path: asset }) => ({
          path: path.join(frontend, "public", asset),
        }));
      },
    },
  ],
  loader: { ".woff2": "dataurl" },
  bundle: true,
  minify: true,
  write: false,
});
await writeFile(
  "widget.html",
  `<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EtchBI single number</title><style>${css.outputFiles[0].text}
body { background:var(--paper); color:var(--ink); font-family:var(--font-sans); }
button { font:inherit; color:inherit; background:var(--raised); border:1px solid var(--rule-ink); }
.grid {display:grid} .flex {display:flex} .flex-wrap {flex-wrap:wrap}
</style><main id="visual">Waiting for the EtchBI result…</main><p role="status" id="status"></p>
<script>${bundle.outputFiles[0].text.replace(/<\/script/gi, "<\\/script")}</script></html>`,
);
