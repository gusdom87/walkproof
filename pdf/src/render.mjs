// Turn a Markdown source with front matter into one self-contained HTML document.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import MarkdownIt from 'markdown-it';
import container from 'markdown-it-container';
import footnote from 'markdown-it-footnote';
import YAML from 'yaml';
import { BuildError } from './errors.mjs';
import { currencyDigits, formatMoney, lineAmount, parsePrice, sum } from './money.mjs';

const KIT = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const STYLE = fs.readFileSync(path.join(KIT, 'templates', 'style.css'), 'utf8');

export const KINDS = { proposal: 'Proposal', guide: 'Handover Guide', cheatsheet: 'AI Cheat Sheet' };
const REQUIRED = ['kind', 'client', 'property', 'date', 'prepared_by', 'status'];
const OPTIONAL = ['title', 'subtitle', 'label', 'cover_art', 'cover_art_focus', 'cover_text'];
const FOCUS = { top: 'center top', center: 'center center', bottom: 'center bottom' };
const CALLOUTS = { 'key-finding': 'Key finding', risk: 'Risk', why: 'Why we did this', notice: 'Notice' };
const MIME = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.svg': 'image/svg+xml', '.webp': 'image/webp' };

// Characters drawn from the colour emoji font: default-emoji symbols, flags (regional indicators),
// keycaps and anything forced to emoji style. Text symbols such as © and ™ copy out fine and are allowed.
const EMOJI = /[\p{Emoji_Presentation}\u{1F1E6}-\u{1F1FF}\u{FE0F}\u{20E3}]/u;
const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const cssString = (s) => `"${String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/[\r\n]+/g, ' ')}"`;

function parseDate(value, what) {
  const text = String(value ?? '').trim();
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  const d = m && new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  if (!d || d.getUTCMonth() !== +m[2] - 1) throw new BuildError(`${what} must be a date like 2026-11-24, got ${JSON.stringify(value)}`);
  return d.toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric', timeZone: 'UTC' });
}

// Split off and check the front matter. Returns { meta, body, bodyLine }.
export function parseSource(text, file) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(text);
  if (!m) throw new BuildError(`${file}: the source must start with front matter between two --- lines`);
  let meta;
  try {
    meta = YAML.parse(m[1]) ?? {};
  } catch (e) {
    throw new BuildError(`${file}: front matter is not valid YAML: ${e.message}`);
  }
  if (typeof meta !== 'object' || Array.isArray(meta)) throw new BuildError(`${file}: front matter must be key: value lines`);
  for (const key of Object.keys(meta))
    if (![...REQUIRED, ...OPTIONAL].includes(key))
      throw new BuildError(`${file}: unknown front matter field '${key}'. Allowed: ${[...REQUIRED, ...OPTIONAL].join(', ')}`);
  const missing = REQUIRED.filter((k) => meta[k] === undefined || meta[k] === null || String(meta[k]).trim() === '');
  if (missing.length) throw new BuildError(`${file}: missing required front matter field${missing.length > 1 ? 's' : ''}: ${missing.join(', ')}`);
  if (!KINDS[meta.kind]) throw new BuildError(`${file}: kind must be one of ${Object.keys(KINDS).join(', ')}, got '${meta.kind}'`);
  if (!['draft', 'final'].includes(meta.status)) throw new BuildError(`${file}: status must be draft or final, got '${meta.status}'`);
  meta.dateText = parseDate(meta.date, `${file}: date`);
  meta.title = meta.title ?? KINDS[meta.kind];
  if (meta.cover_art_focus !== undefined && !FOCUS[meta.cover_art_focus])
    throw new BuildError(`${file}: cover_art_focus must be top, center or bottom, got '${meta.cover_art_focus}'`);
  if (meta.cover_art_focus !== undefined && !meta.cover_art) throw new BuildError(`${file}: cover_art_focus needs cover_art`);
  if (meta.cover_text !== undefined && !['top', 'bottom'].includes(meta.cover_text))
    throw new BuildError(`${file}: cover_text must be top or bottom, got '${meta.cover_text}'`);
  if (meta.cover_text !== undefined && !meta.cover_art) throw new BuildError(`${file}: cover_text needs cover_art`);
  if (meta.cover_art !== undefined) {
    const art = String(meta.cover_art ?? '');
    if (/^[a-z]+:/i.test(art)) throw new BuildError(`${file}: cover_art must be a local file (no network at build time)`);
    if (!/\.(png|jpe?g)$/i.test(art)) throw new BuildError(`${file}: cover_art must be a .png or .jpg file, got '${art}'`);
    meta.coverArtFile = path.resolve(path.dirname(path.resolve(file)), art);
    if (!fs.existsSync(meta.coverArtFile)) throw new BuildError(`${file}: cover_art not found: ${meta.coverArtFile}`);
  }
  return { meta, body: text.slice(m[0].length), bodyLine: m[0].split('\n').length };
}

// ---------- data blocks ----------

function parseBlock(token, ctx) {
  const name = token.info.trim().split(/\s+/)[0];
  const where = `${ctx.file}: line ${token.map[0] + ctx.bodyLine}: ${name} block`;
  let data;
  try {
    data = YAML.parse(token.content);
  } catch (e) {
    throw new BuildError(`${where} is not valid YAML: ${e.message}`);
  }
  return { data, where };
}

function checkKeys(obj, allowed, required, where) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) throw new BuildError(`${where}: expected key: value pairs`);
  for (const k of Object.keys(obj)) if (!allowed.includes(k)) throw new BuildError(`${where}: unknown field '${k}'. Allowed: ${allowed.join(', ')}`);
  for (const k of required)
    if (obj[k] === undefined || obj[k] === null || obj[k] === '') throw new BuildError(`${where}: missing field '${k}'`);
}

function listOf(data, where, field) {
  if (!Array.isArray(data) || !data.length) throw new BuildError(`${where}: ${field} must be a list with at least one entry`);
  return data;
}

function renderQuote(token, ctx) {
  const { data, where } = parseBlock(token, ctx);
  checkKeys(data, ['currency', 'valid_until', 'items', 'tiers'], ['valid_until'], where);
  const currency = data.currency ?? 'USD';
  let digits;
  try {
    digits = currencyDigits(currency);
  } catch {
    throw new BuildError(`${where}: unknown currency '${currency}'`);
  }
  const money = (c) => (c === null ? '<span class="pending">Price pending</span>' : formatMoney(c, currency));
  const unitMoney = (c) => (c === null ? '<span class="pending">Pending</span>' : formatMoney(c, currency));
  const total = (list) => (list.some((v) => v === null) ? null : sum(list));
  const validity = parseDate(data.valid_until, `${where}: valid_until`);
  if (!!data.items === !!data.tiers) throw new BuildError(`${where}: use either items (one option) or tiers (options side by side), not both or neither`);

  const lines = (items, w) =>
    listOf(items, w, 'items').map((item, i) => {
      const iw = `${w}: item ${i + 1}`;
      checkKeys(item, ['name', 'description', 'quantity', 'unit_price', 'group'], ['name', 'quantity', 'unit_price'], iw);
      // unit_price: pending (drafts only) prints "Price pending"; any sum that includes it is pending too.
      if (String(item.unit_price).trim().toLowerCase() === 'pending') {
        if (ctx.meta.status !== 'draft') throw new BuildError(`${iw}: unit_price is pending; fill in all prices before status: final`);
        lineAmount(item.quantity, 0, `${iw} (${currency})`, digits); // still check the quantity
        return { ...item, unit: null, amount: null };
      }
      return { ...item, unit: parsePrice(item.unit_price, `${iw}: unit_price (${currency})`, digits), amount: lineAmount(item.quantity, item.unit_price, `${iw} (${currency})`, digits) };
    });
  const md = ctx.md;
  let html;
  if (data.items) {
    const rows = lines(data.items, where);
    const groups = [...new Set(rows.map((r) => r.group ?? ''))];
    if (groups.length > 1 && groups.includes('')) throw new BuildError(`${where}: when one item has a group, every item needs one`);
    const body = [];
    for (const g of groups) {
      const inGroup = rows.filter((r) => (r.group ?? '') === g);
      if (g) body.push(`<tr class="group-row"><td colspan="4">${esc(g)}</td></tr>`);
      for (const r of inGroup)
        body.push(
          `<tr><td><span class="item-name">${md.renderInline(String(r.name))}</span>${r.description ? `<span class="item-desc">${md.renderInline(String(r.description))}</span>` : ''}</td>` +
            `<td class="num">${esc(r.quantity)}</td><td class="num">${unitMoney(r.unit)}</td><td class="num">${money(r.amount)}</td></tr>`,
        );
      if (g) body.push(`<tr class="subtotal-row"><td colspan="3">Subtotal: ${esc(g)}</td><td class="num">${money(total(inGroup.map((r) => r.amount)))}</td></tr>`);
    }
    body.push(`<tr class="total-row"><td colspan="3">Total</td><td class="num">${money(total(rows.map((r) => r.amount)))}</td></tr>`);
    html = `<table class="quote-table"><thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Unit price</th><th class="num">Amount</th></tr></thead><tbody>${body.join('')}</tbody></table>`;
  } else {
    const tiers = listOf(data.tiers, where, 'tiers');
    if (tiers.length > 3) throw new BuildError(`${where}: at most 3 tiers fit side by side, got ${tiers.length}`);
    const cards = tiers.map((t, i) => {
      const tw = `${where}: tier ${i + 1}`;
      checkKeys(t, ['name', 'summary', 'recommended', 'items'], ['name', 'items'], tw);
      const rows = lines(t.items, tw);
      const items = rows
        .map(
          (r) =>
            `<li><span class="tier-item"><span class="item-name">${md.renderInline(String(r.name))}</span><span class="num">${money(r.amount)}</span></span>` +
            `<span class="item-desc">${r.description ? `${md.renderInline(String(r.description))} · ` : ''}${esc(r.quantity)} × ${unitMoney(r.unit)}</span></li>`,
        )
        .join('');
      return (
        `<div class="tier${t.recommended ? ' recommended' : ''}">${t.recommended ? '<div class="tier-flag">Recommended</div>' : ''}` +
        `<div class="tier-name">${esc(t.name)}</div><div class="tier-total">${money(total(rows.map((r) => r.amount)))}</div>` +
        `${t.summary ? `<p class="tier-summary">${md.renderInline(String(t.summary))}</p>` : ''}<ul>${items}</ul>` +
        `<div class="tier-foot"><span>Total</span><span class="num">${money(total(rows.map((r) => r.amount)))}</span></div></div>`
      );
    });
    html = `<div class="tiers tiers-${tiers.length}">${cards.join('')}</div>`;
  }
  return `<div class="quote">${html}<p class="quote-validity">Prices in ${esc(currency)}. This quote is valid until <strong>${validity}</strong>.</p></div>`;
}

function renderGameplan(token, ctx) {
  const { data, where } = parseBlock(token, ctx);
  const rows = listOf(data, where, 'the block').map((row, i) => {
    checkKeys(row, ['pain', 'action', 'result'], ['pain', 'action', 'result'], `${where}: entry ${i + 1}`);
    const cell = (v) => `<td>${ctx.md.renderInline(String(v))}</td>`;
    return `<tr>${cell(row.pain)}${cell(row.action)}${cell(row.result)}</tr>`;
  });
  return `<table class="gameplan"><thead><tr><th>Your pain point</th><th>What we will do</th><th>Expected result</th></tr></thead><tbody>${rows.join('')}</tbody></table>`;
}

function renderTimeline(token, ctx) {
  const { data, where } = parseBlock(token, ctx);
  const items = listOf(data, where, 'the block').map((row, i) => {
    checkKeys(row, ['when', 'what'], ['when', 'what'], `${where}: entry ${i + 1}`);
    return `<li><span class="when">${esc(row.when)}</span><span class="what">${ctx.md.renderInline(String(row.what))}</span></li>`;
  });
  return `<ol class="timeline">${items.join('')}</ol>`;
}

function renderChart(token, ctx) {
  const { data, where } = parseBlock(token, ctx);
  checkKeys(data, ['title', 'prefix', 'suffix', 'caption', 'bars'], ['title', 'bars'], where);
  const bars = listOf(data.bars, where, 'bars').map((b, i) => {
    checkKeys(b, ['label', 'value', 'highlight'], ['label', 'value'], `${where}: bar ${i + 1}`);
    if (typeof b.value !== 'number' || b.value < 0) throw new BuildError(`${where}: bar ${i + 1}: value must be a number of 0 or more`);
    return b;
  });
  const max = Math.max(...bars.map((b) => b.value)) || 1;
  const fmt = (v) => `${data.prefix ?? ''}${v.toLocaleString('en-US')}${data.suffix ?? ''}`;
  // HTML rather than SVG, so long labels wrap instead of running off the edge.
  const rows = bars
    .map(
      (b) =>
        `<div class="bar-row"><span class="bar-label">${esc(b.label)}</span><span class="bar-track">` +
        `<span class="${b.highlight ? 'bar-fill bar-hi' : 'bar-fill'}" style="width:${((80 * b.value) / max).toFixed(2)}%"></span>` +
        `<span class="bar-value">${esc(fmt(b.value))}</span></span></div>`,
    )
    .join('');
  return (
    `<figure class="chart"><figcaption class="chart-title">${esc(data.title)}</figcaption><div class="bars">${rows}</div>` +
    `${data.caption ? `<p class="chart-caption">${ctx.md.renderInline(String(data.caption))}</p>` : ''}</figure>`
  );
}

const BLOCKS = { quote: renderQuote, gameplan: renderGameplan, timeline: renderTimeline, chart: renderChart };

// ---------- markdown setup ----------

function makeMarkdown(ctx) {
  const md = new MarkdownIt({ html: false, linkify: true, typographer: true });
  ctx.md = md;
  md.use(footnote);
  for (const [name, label] of Object.entries(CALLOUTS)) {
    md.use(container, name, {
      render(tokens, idx) {
        const t = tokens[idx];
        if (t.nesting !== 1) return '</div></aside>\n';
        const title = t.info.trim().slice(name.length).trim();
        return `<aside class="callout callout-${name}"><div class="callout-label">${label}</div><div class="callout-body">${title ? `<p class="callout-title">${md.renderInline(title)}</p>` : ''}\n`;
      },
    });
  }
  md.use(container, 'prompt', {
    render(tokens, idx) {
      const t = tokens[idx];
      if (t.nesting !== 1) return '</section>\n';
      const title = t.info.trim().slice('prompt'.length).trim();
      return `<section class="prompt-card"><h3 class="prompt-title">${md.renderInline(title || 'Prompt')}</h3>\n`;
    },
  });

  const defaultFence = md.renderer.rules.fence;
  md.renderer.rules.fence = (tokens, idx, options, env, self) => {
    const t = tokens[idx];
    const name = t.info.trim().split(/\s+/)[0];
    if (BLOCKS[name]) return BLOCKS[name](t, ctx);
    if (t.meta?.prompt) return `<pre class="prompt-text"><code>${esc(t.content.replace(/\n$/, ''))}</code></pre>\n`;
    return defaultFence(tokens, idx, options, env, self);
  };

  md.renderer.rules.image = (tokens, idx) => {
    const t = tokens[idx];
    const src = t.attrGet('src');
    const where = `${ctx.file}: image ${src}`;
    if (/^[a-z]+:/i.test(src)) throw new BuildError(`${where}: only local image files are allowed (no network at build time); save the image beside the source`);
    const file = path.resolve(ctx.dir, decodeURI(src));
    const mime = MIME[path.extname(file).toLowerCase()];
    if (!mime) throw new BuildError(`${where}: use a .png, .jpg, .gif, .svg or .webp file`);
    if (!fs.existsSync(file)) throw new BuildError(`${where}: file not found: ${file}`);
    const data = `data:${mime};base64,${fs.readFileSync(file).toString('base64')}`;
    const alt = esc((t.children ?? []).map((c) => c.content).join(''));
    const caption = t.attrGet('title');
    return `<span class="figure"><img src="${data}" alt="${alt}" data-src="${esc(file)}">${caption ? `<span class="caption">${esc(caption)}</span>` : ''}</span>`;
  };

  // Visible URL after named links in the Sources list, so a printed copy still shows where a fact came from.
  md.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
    const t = tokens[idx];
    if (t.markup !== 'linkify' && /^https?:/.test(t.attrGet('href'))) t.attrJoin('class', 'ext');
    return self.renderToken(tokens, idx, options);
  };
  md.renderer.rules.footnote_caption = (tokens, idx) => String(tokens[idx].meta.id + 1 + (tokens[idx].meta.subId > 0 ? `:${tokens[idx].meta.subId}` : ''));
  md.renderer.rules.footnote_block_open = () => '<section class="sources"><h2>Sources</h2><ol class="sources-list">\n';
  md.renderer.rules.footnote_block_close = () => '</ol></section>\n';
  md.renderer.rules.footnote_anchor = () => '';

  // Checklists: "- [ ] task" and "- [x] task".
  md.core.ruler.after('inline', 'checklist', (state) => {
    const tokens = state.tokens;
    for (let i = 2; i < tokens.length; i++) {
      const t = tokens[i];
      if (t.type !== 'inline' || tokens[i - 1].type !== 'paragraph_open' || tokens[i - 2].type !== 'list_item_open') continue;
      const m = /^\[([ xX])\]\s+/.exec(t.content);
      if (!m) continue;
      const first = t.children[0];
      first.content = first.content.replace(/^\[([ xX])\]\s+/, '');
      const box = new state.Token('html_inline', '', 0);
      box.content = `<span class="box${m[1] === ' ' ? '' : ' checked'}" aria-hidden="true"></span>`;
      t.children.unshift(box);
      tokens[i - 2].attrJoin('class', 'check-item');
      for (let j = i - 3; j >= 0; j--)
        if (tokens[j].type === 'bullet_list_open' && tokens[j].level === tokens[i - 2].level - 1) {
          tokens[j].attrSet('class', 'checklist');
          break;
        }
    }
  });

  // Prompt cards and proposal structure.
  md.core.ruler.push('client_doc_checks', (state) => state.inlineMode || checkStructure(state, ctx));
  return md;
}

function headingText(tokens, i) {
  return tokens[i + 1]?.content ?? '';
}

// True when something other than a heading follows the heading at index i, before the next heading of
// the same or a higher level. Footnote definitions do not count: they move to the Sources list.
function hasContent(tokens, i) {
  const level = Number(tokens[i].tag.slice(1));
  for (let j = i + 3; j < tokens.length; j++) {
    const t = tokens[j];
    if (t.type === 'heading_open' && Number(t.tag.slice(1)) <= level) return false;
    if (t.type.startsWith('footnote_block')) return false;
    if (t.type === 'heading_open') {
      j += 2;
      continue;
    }
    if (t.nesting !== -1 && !t.type.startsWith('footnote')) return true;
  }
  return false;
}

function checkStructure(state, ctx) {
  const tokens = state.tokens;
  const line = (t) => (t.map ? t.map[0] + ctx.bodyLine : '?');
  let prompts = 0;
  for (let i = 0; i < tokens.length; i++) {
    if (tokens[i].type !== 'container_prompt_open') continue;
    prompts++;
    const open = tokens[i];
    const where = `${ctx.file}: line ${line(open)}: prompt card`;
    let depth = 0, end = i;
    for (let j = i; j < tokens.length; j++) {
      if (tokens[j].type === 'container_prompt_open') depth++;
      if (tokens[j].type === 'container_prompt_close' && --depth === 0) {
        end = j;
        break;
      }
    }
    const fences = [];
    const found = { in: false, out: false };
    for (let j = i + 1; j < end; j++) {
      const t = tokens[j];
      if (t.type === 'fence') fences.push(t);
      if (t.type === 'inline' && tokens[j - 1].type === 'paragraph_open') {
        const m = /^(?:\*\*)?(Paste in|You get back):(?:\*\*)?\s*/i.exec(t.content);
        if (!m) continue;
        const key = /paste/i.test(m[1]) ? 'in' : 'out';
        const rest = t.content.slice(m[0].length).trim();
        if (!rest) throw new BuildError(`${where}: the '${m[1]}:' line is empty; say what to ${key === 'in' ? 'paste in' : 'expect back'}`);
        found[key] = true;
        const html = new state.Token('html_block', '', 0);
        html.content = `<p class="prompt-${key}"><span class="prompt-key">${key === 'in' ? 'Paste in' : 'You get back'}</span> ${ctx.md.renderInline(rest)}</p>\n`;
        tokens.splice(j - 1, 3, html);
        end -= 2;
        j -= 1;
      }
    }
    if (fences.length !== 1) throw new BuildError(`${where}: needs exactly one fenced code block holding the prompt, found ${fences.length}`);
    if (!found.in) throw new BuildError(`${where}: needs a 'Paste in:' line`);
    if (!found.out) throw new BuildError(`${where}: needs a 'You get back:' line`);
    // PDF text keeps no blank lines, indents or runs of spaces, so a prompt with them would not copy out exactly.
    const fence = fences[0];
    const lines = fence.content.replace(/\n$/, '').split('\n').map((l) => l.trimEnd());
    const at = (i) => `${ctx.file}: line ${line(fence) + 1 + i}: prompt`;
    if (lines.every((l) => l === '')) throw new BuildError(`${where}: the prompt block is empty`);
    lines.forEach((l, i) => {
      if (l === '') throw new BuildError(`${at(i)}: remove the blank line; blank lines are lost when the prompt is copied from the PDF`);
      if (/^\s/.test(l)) throw new BuildError(`${at(i)}: remove the indent; indents are lost when the prompt is copied from the PDF`);
      if (/\t| {2,}/.test(l)) throw new BuildError(`${at(i)}: use single spaces; a tab or a run of spaces breaks the line when the prompt is copied from the PDF`);
      if (EMOJI.test(l)) throw new BuildError(`${at(i)}: remove the emoji; emoji do not copy out of a PDF in the right place. Use a word instead`);
    });
    fence.content = `${lines.join('\n')}\n`;
    fence.meta = { ...(fence.meta ?? {}), prompt: true };
  }

  if (ctx.meta.kind === 'cheatsheet' && prompts === 0) throw new BuildError(`${ctx.file}: a cheat sheet needs at least one ::: prompt card`);
  if (ctx.meta.kind !== 'proposal') return;

  // Required parts, in this order: Summary, Findings, Game plan, Timeline, then the quote as the last section.
  const isBlock = (t, name) => t.type === 'fence' && t.info.trim().split(/\s+/)[0] === name;
  const quotes = tokens.filter((t) => isBlock(t, 'quote'));
  if (quotes.length !== 1) throw new BuildError(`${ctx.file}: a proposal needs exactly one \`\`\`quote block, found ${quotes.length}`);
  const section = (re) => tokens.findIndex((t, i) => t.type === 'heading_open' && ['h1', 'h2'].includes(t.tag) && re.test(headingText(tokens, i)));
  const parts = [
    ['a ## Summary section', section(/summary/i)],
    ['a ## Findings section', section(/findings/i)],
    ['a ```gameplan block (pain point, what we will do, expected result)', tokens.findIndex((t) => isBlock(t, 'gameplan'))],
    ['a ```timeline block', tokens.findIndex((t) => isBlock(t, 'timeline'))],
    ['the ```quote block', tokens.indexOf(quotes[0])],
  ];
  for (const [name, at] of parts) if (at < 0) throw new BuildError(`${ctx.file}: a proposal needs ${name}`);
  for (const [name, at] of parts.slice(0, 2)) if (!hasContent(tokens, at)) throw new BuildError(`${ctx.file}: line ${line(tokens[at])}: ${name.slice(2)} is empty; write it`);
  for (let i = 1; i < parts.length; i++)
    if (parts[i][1] < parts[i - 1][1])
      throw new BuildError(`${ctx.file}: put the proposal parts in this order: Summary, Findings, Game plan, Timeline, quote (${parts[i][0]} comes before ${parts[i - 1][0]})`);
  const q = parts[4][1];
  let quoteSection = -1;
  for (let i = q; i >= 0; i--)
    if (tokens[i].type === 'heading_open' && ['h1', 'h2'].includes(tokens[i].tag)) {
      quoteSection = i;
      break;
    }
  if (quoteSection < parts[3][1]) throw new BuildError(`${ctx.file}: put the quote block under its own ## heading, as the last section`);
  tokens[quoteSection].attrJoin('class', 'quote-section');
  let nextSteps = false;
  for (let i = q; i < tokens.length; i++) {
    const t = tokens[i];
    if (t.type !== 'heading_open') continue;
    if (['h1', 'h2'].includes(t.tag)) throw new BuildError(`${ctx.file}: line ${line(t)}: the quote must be the last section, but '${headingText(tokens, i)}' comes after it`);
    if (/next steps/i.test(headingText(tokens, i))) {
      if (!hasContent(tokens, i)) throw new BuildError(`${ctx.file}: line ${line(t)}: the Next steps section is empty; list the steps`);
      nextSteps = true;
    }
  }
  if (!nextSteps) throw new BuildError(`${ctx.file}: add a '### Next steps' heading after the quote block`);
}

// ---------- document ----------

function fontFaces(brand) {
  const out = [];
  for (const font of Object.values(brand.fonts))
    for (const file of font.files) {
      const name = path.basename(file);
      const italic = /italic/i.test(name);
      const variable = /\[wght\]|variable/i.test(name);
      const weight = variable ? '100 900' : /black/i.test(name) ? 900 : /extrabold/i.test(name) ? 800 : /semibold/i.test(name) ? 600 : /bold/i.test(name) ? 700 : /medium/i.test(name) ? 500 : /light/i.test(name) ? 300 : 400;
      out.push(`@font-face{font-family:${cssString(font.family)};src:url("${encodeURI(`file://${file}`)}");font-weight:${weight};font-style:${italic ? 'italic' : 'normal'};}`);
    }
  return out.join('\n');
}

// Text colour for words on the primary colour: white, or the brand's text colour when the primary is pale.
// WCAG relative luminance and contrast ratio of two hex colours.
const luminance = (hex) => hexRgb(hex).split(',').map((c) => c / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (a, b) => (Math.max(luminance(a), luminance(b)) + 0.05) / (Math.min(luminance(a), luminance(b)) + 0.05);

// Text or marks drawn on the accent fill: white or the primary colour, whichever reads better on it.
function onAccent(accent, primary) {
  return contrast('#ffffff', accent) >= contrast(primary, accent) ? '#ffffff' : primary;
}

function onColour(primary, text) {
  return contrast('#ffffff', primary) >= contrast(text, primary) ? '255,255,255' : hexRgb(text);
}

function hexRgb(hex) {
  const h = hex.length === 4 ? hex.slice(1).replace(/./g, (x) => x + x) : hex.slice(1);
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)).join(',');
}

function cover(meta, brand) {
  const firm = brand.name || meta.prepared_by;
  const nameSpan = !brand.logo || brand.coverNameWithLogo ? `<span class="brand-name">${esc(firm)}</span>` : '';
  const logo = brand.logo
    ? `<img class="cover-logo" data-src="${esc(brand.logo)}" src="data:${MIME[path.extname(brand.logo).toLowerCase()] ?? 'image/png'};base64,${fs.readFileSync(brand.logo).toString('base64')}" alt="">`
    : '';
  const row = (k, v) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`;
  const metaRows = `${row('Client', meta.client)}${row('Property', meta.property)}${row('Date', meta.dateText)}${row('Prepared by', meta.prepared_by)}${row('Status', meta.status === 'draft' ? 'Draft' : 'Final')}`;
  if (meta.coverArtFile) {
    // Full-bleed illustration; the text sits on a scrim in the brand's primary colour, so it reads on any art.
    const mime = /\.png$/i.test(meta.coverArtFile) ? 'image/png' : 'image/jpeg';
    const src = `data:${mime};base64,${fs.readFileSync(meta.coverArtFile).toString('base64')}`;
    // Text on top: art made with a calm top area. Keep the top of the art in view unless told otherwise.
    const top = meta.cover_text === 'top';
    const focus = FOCUS[meta.cover_art_focus ?? (top ? 'top' : 'center')];
    const brandRow = `<div class="cover-brand">${logo}${nameSpan}</div>`;
    return `<section class="cover cover-art${top ? ' text-top' : ''}">
  <img class="cover-image" src="${src}" alt="" data-src="${esc(meta.coverArtFile)}" style="object-position:${focus}">
  ${top ? '' : `<div class="cover-top">${brandRow}</div>`}
  <div class="cover-panel">
    ${top ? `<div class="cover-head"><div class="cover-kind">${esc(meta.label ?? KINDS[meta.kind])}</div>${brandRow}</div>` : `<div class="cover-kind">${esc(meta.label ?? KINDS[meta.kind])}</div>`}
    <h1 class="cover-title">${esc(meta.title)}</h1>
    ${meta.subtitle ? `<p class="cover-subtitle">${esc(meta.subtitle)}</p>` : ''}
    <dl class="cover-meta">${metaRows}</dl>
  </div>
</section>`;
  }
  return `<section class="cover">
  <div class="cover-band">
    <div class="cover-brand">${logo}${nameSpan}</div>
    <div class="cover-heading">
      <div class="cover-kind">${esc(meta.label ?? KINDS[meta.kind])}</div>
      <h1 class="cover-title">${esc(meta.title)}</h1>
      ${meta.subtitle ? `<p class="cover-subtitle">${esc(meta.subtitle)}</p>` : ''}
    </div>
  </div>
  <dl class="cover-meta">${metaRows}</dl>
</section>`;
}

export function renderDocument(text, file, brand) {
  const { meta, body, bodyLine } = parseSource(text, file);
  const ctx = { file, dir: path.dirname(path.resolve(file)), meta, bodyLine };
  const md = makeMarkdown(ctx);
  let content;
  try {
    content = md.render(body);
  } catch (e) {
    if (e instanceof BuildError) throw e;
    throw new BuildError(`${file}: ${e.message}`);
  }
  const c = brand.colors;
  const f = brand.fonts;
  const firm = brand.name || meta.prepared_by;
  const marginBox = `font-family:${cssString(f.body.family)},sans-serif;font-size:8pt;color:${c.muted};`;
  const css = `${fontFaces(brand)}
:root{--primary:${c.primary};--accent:${c.accent};--text:${c.text};--muted:${c.muted};--surface:${c.surface};--risk:${c.risk};
--font-heading:${cssString(f.heading.family)},sans-serif;--font-display:${cssString(f.display.family)},${cssString(f.heading.family)},serif;--display-weight:${f.display.weight};--primary-rgb:${hexRgb(c.primary)};--on-primary:${onColour(c.primary, c.text)};--on-accent:${onAccent(c.accent, c.primary)};--font-body:${cssString(f.body.family)},sans-serif;--font-mono:${cssString(f.mono.family)},monospace;}
@page{size:Letter;margin:0.85in 0.8in 0.8in;
  @top-left{content:${cssString(firm)};${marginBox}vertical-align:bottom;padding-bottom:10pt;}
  @top-right{content:${cssString(meta.title)};${marginBox}vertical-align:bottom;padding-bottom:10pt;}
  @bottom-left{content:${cssString(`${meta.client} · ${meta.property}`)};${marginBox}vertical-align:top;padding-top:10pt;}
  @bottom-right{content:"Page " counter(page) " of " counter(pages);${marginBox}vertical-align:top;padding-top:10pt;}}
@page cover{margin:0;@top-left{content:none}@top-right{content:none}@bottom-left{content:none}@bottom-right{content:none}}
${STYLE}`;
  const html = `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>${esc(meta.title)} · ${esc(meta.client)}</title>
<style>${css}</style></head>
<body class="kind-${meta.kind} status-${meta.status}${brand.fonts.display.explicit ? ' has-display' : ''}">
${cover(meta, brand)}
<main class="content">
${content}
</main>
</body></html>`;
  return { meta, html };
}
