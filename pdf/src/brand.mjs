// Load the brand file: business name, logo, colours and fonts.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import YAML from 'yaml';
import { BuildError } from './errors.mjs';

const KIT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
export const DEFAULT_BRAND = path.join(KIT, 'brand', 'default.yml');
const COLORS = ['primary', 'accent', 'text', 'muted', 'surface', 'risk'];
const FONTS = ['heading', 'body', 'mono'];

// --brand, then $CLIENT_DOC_BRAND, then the built-in look.
export function findBrand(flag, env = process.env) {
  if (flag) return flag;
  if (env.CLIENT_DOC_BRAND) return env.CLIENT_DOC_BRAND;
  return DEFAULT_BRAND;
}

function resolvePath(p, dir) {
  const expanded = p.startsWith('~/') ? path.join(os.homedir(), p.slice(2)) : p;
  return path.resolve(dir, expanded);
}

// A bare font file name is looked up beside the brand file, then in the kit's own fonts folder,
// so a copy of default.yml works from anywhere.
function resolveFont(p, dir) {
  const beside = resolvePath(p, dir);
  if (fs.existsSync(beside) || p.includes('/')) return beside;
  return path.join(KIT, 'fonts', p);
}

export function loadBrand(file) {
  if (!fs.existsSync(file)) throw new BuildError(`brand file not found: ${file}`);
  let raw;
  try {
    raw = YAML.parse(fs.readFileSync(file, 'utf8')) ?? {};
  } catch (e) {
    throw new BuildError(`brand file ${file}: ${e.message}`);
  }
  const dir = path.dirname(file);
  // Missing keys fall back to the built-in look, so a brand file can set only what it changes.
  const base = file === DEFAULT_BRAND ? {} : YAML.parse(fs.readFileSync(DEFAULT_BRAND, 'utf8'));
  const brand = { file, name: raw.name ?? base.name ?? '', logo: null, colors: {}, fonts: {} };

  // With a logo, the cover shows the logo alone unless the brand asks for the name beside it (icon-style logos).
  brand.coverNameWithLogo = raw.cover_name_with_logo ?? false;
  if (typeof brand.coverNameWithLogo !== 'boolean') throw new BuildError(`brand file ${file}: cover_name_with_logo must be true or false`);
  const logo = raw.logo ?? '';
  if (logo) {
    brand.logo = resolvePath(logo, dir);
    if (!fs.existsSync(brand.logo)) throw new BuildError(`brand file ${file}: logo not found: ${brand.logo}`);
  }
  for (const key of COLORS) {
    const value = raw.colors?.[key] ?? base.colors?.[key];
    if (!/^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$/.test(String(value)))
      throw new BuildError(`brand file ${file}: colors.${key} must be a hex colour like "#1F2A44", got ${JSON.stringify(value)}`);
    brand.colors[key] = value;
  }
  for (const key of FONTS) {
    const own = raw.fonts?.[key];
    const font = own ?? base.fonts?.[key];
    if (!font?.family) throw new BuildError(`brand file ${file}: fonts.${key}.family is required`);
    const fontDir = own ? dir : path.dirname(DEFAULT_BRAND);
    const files = (font.files ?? []).map((f) => resolveFont(String(f), fontDir));
    for (const f of files) if (!fs.existsSync(f)) throw new BuildError(`brand file ${file}: font file not found: ${f}`);
    brand.fonts[key] = { family: String(font.family), files };
  }
  // Optional display font for cover titles and section headings; without it they use the heading font.
  const display = raw.fonts?.display;
  if (display) {
    if (!display.family) throw new BuildError(`brand file ${file}: fonts.display.family is required`);
    const files = (display.files ?? []).map((f) => resolveFont(String(f), dir));
    for (const f of files) if (!fs.existsSync(f)) throw new BuildError(`brand file ${file}: font file not found: ${f}`);
    const weight = display.weight ?? 400;
    if (![100, 200, 300, 400, 500, 600, 700, 800, 900].includes(weight)) throw new BuildError(`brand file ${file}: fonts.display.weight must be 100 to 900 in steps of 100`);
    brand.fonts.display = { family: String(display.family), files, weight, explicit: true };
  } else {
    brand.fonts.display = { family: brand.fonts.heading.family, files: [], weight: 700 };
  }
  return brand;
}
