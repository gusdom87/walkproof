// Print the HTML to PDF with a local Chrome (or Edge, or a Playwright-downloaded Chromium). Only file: and data: URLs may load.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { BuildError } from './errors.mjs';

export async function printPdf(html, out, { draft, watermarkColor }) {
  const { chromium } = await import('playwright-core');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'client-doc-'));
  const page_ = path.join(tmp, 'doc.html');
  fs.writeFileSync(page_, html);
  let browser;
  try {
    browser = await launchBrowser(chromium);
    // Measure at the width of the printed text column: Letter (8.5in) less 0.8in margins, at 96 px per inch.
    const page = await browser.newPage({ viewport: { width: Math.round((8.5 - 1.6) * 96), height: 1000 } });
    await page.emulateMedia({ media: 'print' });
    const blocked = [];
    await page.route('**/*', (route) => {
      const url = route.request().url();
      if (url.startsWith('file:') || url.startsWith('data:')) return route.continue();
      blocked.push(url);
      return route.abort();
    });
    await page.goto(pathToFileURL(page_).href, { waitUntil: 'load' });
    const pageHeight = (11 - 0.85 - 0.8) * 96; // printed text area of a Letter page, in CSS px
    const report = await page.evaluate(async (pageHeight) => {
      await document.fonts.ready;
      const failed = [...document.fonts].filter((f) => f.status === 'error').map((f) => f.family);
      // A prompt line that wraps would copy out of the PDF with an extra line break.
      const wrapped = [];
      for (const pre of document.querySelectorAll('pre.prompt-text')) {
        const lineHeight = parseFloat(getComputedStyle(pre).lineHeight);
        const pad = parseFloat(getComputedStyle(pre).paddingTop) + parseFloat(getComputedStyle(pre).paddingBottom);
        const rendered = Math.round((pre.clientHeight - pad) / lineHeight);
        if (rendered > pre.textContent.split('\n').length) wrapped.push(pre.closest('.prompt-card').querySelector('.prompt-title').textContent);
      }
      // Anything wider than the text column would be cut off at the page edge.
      const right = document.querySelector('.content').getBoundingClientRect().right + 1;
      const over = [...document.querySelectorAll('.content *')].filter(
        (el) => !(el instanceof SVGElement) && (el.getBoundingClientRect().right > right || el.scrollWidth > el.clientWidth + 1),
      );
      // Report the innermost offenders only.
      const wide = [...new Set(over.filter((el) => !over.some((o) => o !== el && el.contains(o))).map((el) => (el.textContent || el.localName).trim().slice(0, 60)))];
      // Images that did not decode would print as a broken-image icon.
      const broken = [...document.images].filter((img) => !img.complete || img.naturalWidth === 0).map((img) => img.dataset.src || img.alt);
      // Blocks that must stay whole on one page: lay the content out in page-sized columns, which
      // Chromium breaks with the same rules as printed pages, and see which blocks still split.
      const content = document.querySelector('.content');
      const before = content.getAttribute('style');
      Object.assign(content.style, { columnWidth: `${content.clientWidth}px`, columnGap: '0px', columnFill: 'auto', height: `${pageHeight}px`, width: `${content.clientWidth}px` });
      const keepWhole = 'tbody tr, .callout, .prompt-card, .chart, .figure, .tiers, pre, ol > li, .check-item, h1, h2, h3, h4';
      const split = [...content.querySelectorAll(keepWhole)].filter((el) => !el.closest('.sources-list') && el.getClientRects().length > 1);
      const tall = split.filter((el) => !split.some((o) => o !== el && el.contains(o))).map((el) => el.textContent.trim().replace(/\s+/g, ' ').slice(0, 60));
      if (before === null) content.removeAttribute('style');
      else content.setAttribute('style', before);
      // Cover text that runs past the page edge would be cut off too.
      const page = document.querySelector('.cover').getBoundingClientRect();
      for (const el of document.querySelectorAll('.cover dd, .cover dt, .cover-title, .cover-subtitle, .cover-kind, .cover-brand')) {
        const r = el.getBoundingClientRect();
        if (r.right > page.right + 1 || r.left < page.left - 1 || el.scrollWidth > el.clientWidth + 1) wide.push(`cover: ${el.textContent.trim().slice(0, 60)}`);
      }
      return { failed, wrapped, wide, broken, tall };
    }, pageHeight);
    if (report.failed.length) throw new BuildError(`font failed to load: ${[...new Set(report.failed)].join(', ')}`);
    if (report.broken.length) throw new BuildError(`image could not be read (damaged or not really an image): ${report.broken.join(', ')}`);
    if (report.tall.length)
      throw new BuildError(`too tall to fit on one page, so it would split across pages: ${report.tall.map((t) => `"${t}..."`).join(', ')}. Shorten it or split it into smaller rows or blocks.`);
    if (report.wrapped.length)
      throw new BuildError(`prompt card ${report.wrapped.map((t) => `'${t}'`).join(', ')}: a line is too long for the card and would wrap, so it would not copy out exactly. Keep prompt lines under about 80 characters.`);
    if (blocked.length) throw new BuildError(`the document tried to load from the network, which is not allowed: ${blocked.join(', ')}`);
    const cover = await page.evaluate(chooseCoverText);
    const logoNote = await page.evaluate(checkLogo);
    if (draft) await page.evaluate(addWatermark, watermarkColor);
    await page.pdf({ path: out, format: 'Letter', preferCSSPageSize: true, printBackground: true, outline: true, tagged: true });
    return {
      warnings: report.wide.map((t) => `content is wider than the page and may be cut off: "${t}"`),
      cover,
      logoNote,
    };
  } finally {
    await browser?.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

// Runs in the page. With cover_text: top, look at the art right behind the cover's words. If it is
// calm and light enough for dark text (at least 4.5:1 for nearly every pixel, little variation),
// leave the text on the art; otherwise switch on the band. Returns what it chose, or null.
async function chooseCoverText() {
  const cover = document.querySelector('.cover-art.text-top');
  if (!cover) return null;
  const img = cover.querySelector('.cover-image');
  await img.decode();
  const box = cover.getBoundingClientRect();
  const W = Math.round(box.width), H = Math.round(box.height);
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const g = canvas.getContext('2d');
  // Start from the cover's own background, so transparent parts of the art count as what shows through.
  g.fillStyle = getComputedStyle(cover).backgroundColor;
  g.fillRect(0, 0, W, H);
  // Draw the art the way object-fit: cover shows it.
  const scale = Math.max(W / img.naturalWidth, H / img.naturalHeight);
  const [px, py] = getComputedStyle(img).objectPosition.split(' ').map((v) => parseFloat(v) / 100);
  g.drawImage(img, (W - img.naturalWidth * scale) * px, (H - img.naturalHeight * scale) * py, img.naturalWidth * scale, img.naturalHeight * scale);
  const pixels = g.getImageData(0, 0, W, H).data;
  const lum = (r, g2, b) => [r, g2, b].map((c) => c / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0);
  const rgb = getComputedStyle(cover.querySelector('.cover-title')).color.match(/\d+/g).map(Number);
  const textL = lum(...rgb);
  const values = [];
  const walker = document.createTreeWalker(cover.querySelector('.cover-panel'), NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    if (!walker.currentNode.textContent.trim()) continue;
    const range = document.createRange();
    range.selectNodeContents(walker.currentNode);
    for (const r of range.getClientRects())
      for (let y = Math.max(0, Math.floor(r.top - box.top - 4)); y < Math.min(H, Math.ceil(r.bottom - box.top + 4)); y++)
        for (let x = Math.max(0, Math.floor(r.left - box.left - 4)); x < Math.min(W, Math.ceil(r.right - box.left + 4)); x++) {
          const i = (y * W + x) * 4;
          values.push(lum(pixels[i], pixels[i + 1], pixels[i + 2]));
        }
  }
  const ratio = (l) => (Math.max(l, textL) + 0.05) / (Math.min(l, textL) + 0.05);
  const readable = values.filter((l) => ratio(l) >= 4.5).length / values.length;
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const spread = Math.sqrt(values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length);
  const calm = readable >= 0.99 && spread < 0.1;
  if (!calm) cover.classList.add('band');
  return { mode: calm ? 'on-art' : 'band', readable: Number(readable.toFixed(4)), spread: Number(spread.toFixed(3)) };
}

// Runs in the page. A logo that would nearly vanish on the cover (under 3:1 against what is behind it,
// such as a navy wordmark on the navy band) is drawn in one colour, white or dark, whichever stands out.
async function checkLogo() {
  const img = document.querySelector('.cover .cover-logo');
  if (!img) return null;
  await img.decode();
  const cover = document.querySelector('.cover');
  const box = cover.getBoundingClientRect();
  const r = img.getBoundingClientRect();
  const W = Math.round(box.width), H = Math.round(box.height);
  const canvas = document.createElement('canvas');
  canvas.width = W;
  canvas.height = H;
  const g = canvas.getContext('2d');
  const paint = (el) => {
    const s = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    if (s.backgroundColor && s.backgroundColor !== 'rgba(0, 0, 0, 0)') {
      g.fillStyle = s.backgroundColor;
      g.fillRect(rect.left - box.left, rect.top - box.top, rect.width, rect.height);
    }
    const m = s.backgroundImage.match(/linear-gradient\((?:to bottom, )?(rgba?\([^)]*\))[^,]*, (rgba?\([^)]*\))/); // Chrome drops the default "to bottom"
    if (m) {
      const grad = g.createLinearGradient(0, rect.top - box.top, 0, rect.bottom - box.top);
      grad.addColorStop(0, m[1]);
      grad.addColorStop(1, m[2]);
      g.fillStyle = grad;
      g.fillRect(rect.left - box.left, rect.top - box.top, rect.width, rect.height);
    }
  };
  // What is behind the logo: the cover background, the art, then (optionally) any band or scrim.
  const backdrop = (scrims) => {
    g.clearRect(0, 0, W, H);
    paint(cover);
    const art = cover.querySelector('.cover-image');
    if (art) {
      const scale = Math.max(W / art.naturalWidth, H / art.naturalHeight);
      const [px, py] = getComputedStyle(art).objectPosition.split(' ').map((v) => parseFloat(v) / 100);
      g.drawImage(art, (W - art.naturalWidth * scale) * px, (H - art.naturalHeight * scale) * py, art.naturalWidth * scale, art.naturalHeight * scale);
    }
    for (const el of cover.querySelectorAll(scrims)) paint(el);
    const d = g.getImageData(Math.max(0, r.left - box.left), Math.max(0, r.top - box.top), Math.max(1, r.width), Math.max(1, r.height)).data;
    const out = [];
    for (let i = 0; i < d.length; i += 4) out.push(lum(d, i));
    return out;
  };
  const lum = (d, i) => [d[i], d[i + 1], d[i + 2]].map((c) => c / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((a, v, k) => a + v * [0.2126, 0.7152, 0.0722][k], 0);
  // The logo's own colour: the average of its solid pixels.
  const lc = document.createElement('canvas');
  lc.width = img.naturalWidth;
  lc.height = img.naturalHeight;
  const lg = lc.getContext('2d');
  lg.drawImage(img, 0, 0);
  const d = lg.getImageData(0, 0, lc.width, lc.height).data;
  const solid = [];
  for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 128) solid.push(lum(d, i));
  if (!solid.length) return null;
  const mark = solid.reduce((a, b) => a + b, 0) / solid.length;
  const ratio = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  const median = (list) => [...list].sort((a, b) => a - b)[Math.floor(list.length / 2)];
  const main = median(solid); // the logo's main colour
  // Share of the backdrop the mark stands out from at 3:1 or more.
  const share = (m, back) => back.filter((b) => ratio(m, b) >= 3).length / back.length;
  const withScrims = backdrop('.cover-band, .cover-top, .cover-panel');
  if (share(mark, withScrims) >= 0.95) return null;
  // A bottom-text cover darkens the top of the art for a white brand name. A logo that works on the bare art keeps its colours there instead.
  const top = cover.querySelector('.cover-top');
  if (top) {
    const bare = backdrop('.cover-panel');
    // A brand name beside the logo goes dark on the bare art, so it must read there too.
    const name = top.querySelector('.brand-name');
    let nameOk = true;
    if (name) {
      const nr = name.getBoundingClientRect();
      const dark = lum(getComputedStyle(document.documentElement).getPropertyValue('--primary-rgb').split(',').map(Number), 0);
      backdrop('.cover-panel');
      const nd = g.getImageData(Math.max(0, nr.left - box.left), Math.max(0, nr.top - box.top), Math.max(1, nr.width), Math.max(1, nr.height)).data;
      const behindName = [];
      for (let i = 0; i < nd.length; i += 4) behindName.push(lum(nd, i));
      nameOk = behindName.filter((b) => ratio(dark, b) >= 4.5).length / behindName.length >= 0.95;
    }
    if (share(mark, bare) >= 0.95 && nameOk) {
      top.classList.add('no-scrim');
      return `the logo${name ? ' and name read' : ' reads'} on the art itself, so the top scrim is left off`;
    }
  }
  // Draw it in one colour only when its main colour nearly vanishes (under 2:1), as a navy wordmark on a navy band does.
  // A logo with its own shape and colours, such as a badge, keeps them even at lower contrast.
  if (ratio(main, median(withScrims)) >= 2) return 'the logo is kept in its own colours; it has low contrast with the cover behind it, so check that it stands out';
  const white = share(1, withScrims) >= share(0, withScrims);
  img.classList.add(white ? 'logo-white' : 'logo-dark');
  return `the logo is too close in colour to the cover behind it, so it is drawn in ${white ? 'white' : 'a single dark colour'}`;
}

// Runs in the page: draw DRAFT on a canvas and pin the image to every page.
async function addWatermark(color) {
  const canvas = document.createElement('canvas');
  canvas.width = 1700;
  canvas.height = 2200;
  const g = canvas.getContext('2d');
  g.translate(850, 1100);
  g.rotate(-Math.PI / 5);
  g.font = `700 330px ${getComputedStyle(document.documentElement).getPropertyValue('--font-heading')}`;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillStyle = color;
  g.globalAlpha = 0.09;
  g.fillText('DRAFT', 0, 0);
  // A light outline keeps DRAFT readable on the dark cover band; it disappears on white pages.
  g.globalAlpha = 0.35;
  g.strokeStyle = '#ffffff';
  g.lineWidth = 5;
  g.strokeText('DRAFT', 0, 0);
  const img = document.createElement('img');
  img.className = 'watermark';
  img.alt = '';
  img.src = canvas.toDataURL('image/png');
  document.body.appendChild(img);
  await img.decode();
}

// A downloaded Chromium when PLAYWRIGHT_BROWSERS_PATH points to one, else the installed Chrome or Edge,
// else Playwright's default download location.
async function launchBrowser(chromium) {
  const tries = process.env.PLAYWRIGHT_BROWSERS_PATH ? [{}] : [];
  tries.push({ channel: 'chrome' }, { channel: 'msedge' }, {});
  let last;
  for (const options of tries) {
    try {
      return await chromium.launch(options);
    } catch (e) {
      last = e;
    }
  }
  const why = String(last?.message ?? last).split('\n')[0];
  throw new BuildError(`no browser to print the PDF: install Google Chrome, or run "just setup-browser" (pdf/node_modules/.bin/playwright-core install chromium --only-shell) (${why})`);
}
