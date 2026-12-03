// Money in integer minor units (cents, or whole yen), so totals never pick up floating-point drift.
// Every amount uses the currency's own number of decimals, so displayed lines always add up to the total.
import { BuildError } from './errors.mjs';

export function currencyDigits(currency = 'USD') {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits;
}

// Parse an exact decimal ("1,250.5", 19.99, "7") into an integer count of 1/10^places units.
function toScaled(value, places, what) {
  const text = typeof value === 'number' ? String(value) : String(value ?? '').replace(/,/g, '').trim();
  const m = /^(\d+)(?:\.(\d+))?$/.exec(text);
  if (!m) throw new BuildError(`${what} must be a positive number, got ${JSON.stringify(value)}`);
  const frac = (m[2] ?? '').replace(/0+$/, '');
  if (frac.length > places) throw new BuildError(`${what} allows at most ${places} decimal place${places === 1 ? '' : 's'}, got ${text}`);
  return Number(m[1]) * 10 ** places + Number(frac.padEnd(places, '0') || 0);
}

export const parsePrice = (value, what = 'unit_price', digits = 2) => toScaled(value, digits, what);

// quantity × unit price in minor units, rounded half up to the currency's smallest unit.
export function lineAmount(quantity, unitPrice, what = 'item', digits = 2) {
  const qty = toScaled(quantity, 2, `${what}: quantity`); // hundredths
  if (qty === 0) throw new BuildError(`${what}: quantity must be greater than 0`);
  const unit = parsePrice(unitPrice, `${what}: unit_price`, digits);
  return Math.floor((qty * unit + 50) / 100);
}

export const sum = (list) => list.reduce((a, b) => a + b, 0);

// Format integer minor units without converting through a float.
export function formatMoney(minor, currency = 'USD') {
  const digits = currencyDigits(currency);
  const fmt = new Intl.NumberFormat('en-US', { style: 'currency', currency });
  if (digits === 0) return fmt.format(String(minor));
  const scale = 10 ** digits;
  return fmt.format(`${Math.floor(minor / scale)}.${String(minor % scale).padStart(digits, '0')}`);
}
