/**
 * Genera el PDF del manual del piloto a partir de capitulos/*.html.
 * Uso, desde la raíz del proyecto:  node docs/manual-piloto/generar.mjs
 *
 * Se imprime dos veces: la primera averigua en qué página cae cada tema y la segunda
 * escribe esos números en el índice y en las referencias.
 */
import { createRequire } from 'node:module';
import { readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(here, '../../frontend/package.json'));
const { chromium } = require('@playwright/test');

const OUTPUT = join(here, 'Manual del piloto OhadaERP v1.pdf');
const TEMP = join(here, '.manual.html');

const files = (await readdir(join(here, 'capitulos'))).filter((name) => name.endsWith('.html')).sort();
const body = (await Promise.all(files.map((name) => readFile(join(here, 'capitulos', name), 'utf8')))).join('\n');

/** Página de cada destino del PDF: Chromium escribe sin comprimir los objetos que hacen falta. */
function pagesById(pdf) {
  const text = pdf.toString('latin1');
  const objects = new Map([...text.matchAll(/(?:^|\n)(\d+) 0 obj\s*([\s\S]*?)\s*endobj/g)].map((m) => [m[1], m[2]]));
  const order = [];
  const walk = (ref) => {
    const object = objects.get(ref) ?? '';
    const kids = /\/Kids\s*\[([^\]]*)\]/.exec(object);
    if (kids && /\/Type\s*\/Pages/.test(object)) [...kids[1].matchAll(/(\d+) 0 R/g)].forEach((m) => walk(m[1]));
    else order.push(ref);
  };
  walk(/\/Pages (\d+) 0 R/.exec(text)[1]);
  const pages = {};
  for (const m of text.matchAll(/\/([A-Za-z][\w-]*)\s*\[\s*(\d+) 0 R\s*\/XYZ/g)) pages[m[1]] ??= order.indexOf(m[2]) + 1;
  return { pages, total: order.length };
}

const html = (pages) => `<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>Manual del piloto de OhadaERP, versión 1</title><link rel="stylesheet" href="estilos.css"></head>
<body>${body}<script>window.__pages = ${JSON.stringify(pages)}</script><script src="manual.js"></script></body></html>`;

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  page.on('pageerror', (error) => { throw error; });
  const print = async (pages) => {
    await writeFile(TEMP, html(pages));
    await page.goto(pathToFileURL(TEMP).href);
    await page.evaluate(() => document.fonts.ready);
    return page.pdf({ preferCSSPageSize: true, printBackground: true, outline: true, tagged: true });
  };
  const first = pagesById(await print({}));
  const pdf = await print(first.pages);
  const second = pagesById(pdf);
  const moved = Object.keys(second.pages).filter((id) => second.pages[id] !== first.pages[id]);
  if (moved.length) throw new Error(`Los números de página no son estables: ${moved.join(', ')}`);
  await writeFile(OUTPUT, pdf);
  console.log(`${second.total} páginas · ${(pdf.length / 1e6).toFixed(1)} MB · ${Object.keys(second.pages).length} destinos`);
} finally {
  await browser.close();
  await rm(TEMP, { force: true });
}
