// Bundles the map page script and MapLibre GL JS into the Python package's
// static/ directory, where the server serves them from. Run with
// `npm run build` before building or installing the Python package.
//
//   node build.mjs          production build (minified and pre-compressed)
//   node build.mjs --watch  rebuild on every change, with source maps

import { copyFile, mkdir, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { promisify } from "node:util";
import { brotliCompress, constants, gzip } from "node:zlib";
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

// The server (aiohttp) sends app.js.br or app.js.gz instead of app.js to a
// browser that accepts that encoding - compressed once here, at the highest
// level, instead of on every request. Brotli makes app.js about 4x smaller.
async function precompress() {
  const brotli = promisify(brotliCompress);
  const gz = promisify(gzip);
  for (const name of await readdir(OUT_DIR)) {
    if (!/\.(js|css)$/.test(name)) {
      continue;
    }
    const data = await readFile(`${OUT_DIR}/${name}`);
    const br = await brotli(data, {
      params: {
        [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
        [constants.BROTLI_PARAM_SIZE_HINT]: data.length,
      },
    });
    await writeFile(`${OUT_DIR}/${name}.br`, br);
    await writeFile(`${OUT_DIR}/${name}.gz`, await gz(data, { level: constants.Z_BEST_COMPRESSION }));
    console.log(`  ${name}: ${kb(data.length)} -> ${kb(br.length)} brotli`);
  }
}

function kb(bytes) {
  return `${Math.round(bytes / 1024)} kB`;
}

if (watch) {
  // No compressed copies: the server would keep sending them instead of
  // the rebuilt files (the rm above removed those of earlier builds)
  await (await esbuild.context(options)).watch();
} else {
  await esbuild.build(options);
  await precompress();
}
