// Bundles the map page script and MapLibre GL JS into the Python package's
// static/ directory, where the server serves them from. Run with
// `npm run build` before building or installing the Python package.
//
//   node build.mjs          production build (minified)
//   node build.mjs --watch  rebuild on every change, with source maps

import { copyFile, mkdir, rm } from "node:fs/promises";
import * as esbuild from "esbuild";

const OUT_DIR = "../src/scout_sensor_demo_map/static";
const MAPLIBRE_DIST = "node_modules/maplibre-gl/dist";
const watch = process.argv.includes("--watch");

await rm(OUT_DIR, { recursive: true, force: true });
await mkdir(OUT_DIR, { recursive: true });

// MapLibre parses tiles in a web worker, a separate script it loads at
// runtime (see setWorkerUrl in main.ts). ".js" rather than ".mjs": Python
// before 3.12 serves ".mjs" as application/octet-stream, and browsers refuse
// a module worker of that type.
await copyFile(`${MAPLIBRE_DIST}/maplibre-gl-worker.mjs`, `${OUT_DIR}/maplibre-gl-worker.js`);
await copyFile("node_modules/maplibre-gl/LICENSE.txt", `${OUT_DIR}/maplibre-gl-LICENSE.txt`);

const options = {
  entryPoints: { app: "src/main.ts" }, // also emits app.css (the MapLibre styles)
  outdir: OUT_DIR,
  bundle: true,
  format: "esm",
  target: "es2022",
  minify: !watch,
  sourcemap: watch,
  legalComments: "linked", // licenses of the bundled code go to app.js.LEGAL.txt
  logLevel: "info",
};

if (watch) {
  await (await esbuild.context(options)).watch();
} else {
  await esbuild.build(options);
}
