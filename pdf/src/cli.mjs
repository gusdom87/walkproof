// client-doc build <source.md> -o <out.pdf> [--brand brand.yml]
import fs from 'node:fs';
import path from 'node:path';
import { findBrand, loadBrand } from './brand.mjs';
import { BuildError } from './errors.mjs';
import { printPdf } from './pdf.mjs';
import { renderDocument } from './render.mjs';

const USAGE = `usage: client-doc build <source.md> -o <out.pdf> [--brand <brand.yml>]

Brand file, first found: --brand, $CLIENT_DOC_BRAND,
the built-in neutral look.`;

function parseArgs(argv) {
  const args = { positional: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '-o' || a === '--out') args.out = argv[++i];
    else if (a === '--brand') args.brand = argv[++i];
    else if (a === '-h' || a === '--help') args.help = true;
    else if (a.startsWith('-')) throw new BuildError(`unknown option ${a}\n${USAGE}`);
    else args.positional.push(a);
  }
  return args;
}

async function main(argv) {
  const args = parseArgs(argv);
  if (args.help) return console.log(USAGE);
  const [command, source, ...extra] = args.positional;
  if (command !== 'build' || !source || extra.length || !args.out) throw new BuildError(USAGE);
  if (!fs.existsSync(source)) throw new BuildError(`source not found: ${source}`);
  const brandFile = findBrand(args.brand);
  const brand = loadBrand(path.resolve(brandFile));
  const { meta, html } = renderDocument(fs.readFileSync(source, 'utf8'), source, brand);
  fs.mkdirSync(path.dirname(path.resolve(args.out)), { recursive: true });
  const { warnings, cover, logoNote } = await printPdf(html, path.resolve(args.out), { draft: meta.status === 'draft', watermarkColor: brand.colors.primary });
  for (const w of warnings) console.error(`warning: ${w}`);
  if (logoNote) console.error(`cover: ${logoNote}`);
  if (cover)
    console.error(cover.mode === 'band' ? `cover: the art behind the cover text is busy, so the text sits on a band (${cover.readable * 100}% readable, spread ${cover.spread})` : `cover: dark text straight on the art (${cover.readable * 100}% readable, spread ${cover.spread})`);
  console.error(`built ${args.out} (${meta.kind}, ${meta.status}, brand: ${brandFile})`);
}

main(process.argv.slice(2)).catch((e) => {
  if (e instanceof BuildError) {
    console.error(`client-doc: ${e.message}`);
    process.exit(2);
  }
  console.error(e);
  process.exit(1);
});
