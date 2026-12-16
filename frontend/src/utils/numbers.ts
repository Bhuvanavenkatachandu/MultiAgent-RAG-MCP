/**
 * Strips common currencies, commas, and percentage signs to parse clean numbers.
 * Returns null when the value cannot be interpreted as a number.
 */
export function parseNumericValue(val: unknown): number | null {
  if (val === null || val === undefined) return null;
  const cleaned = String(val).replace(/[$€£₹,]/g, '').replace(/%/g, '').trim();
  if (cleaned === '' || isNaN(Number(cleaned))) return null;
  return Number(cleaned);
}

/** Formats an amount as Indian rupees with lakh/crore digit grouping, e.g. ₹1,02,450.50. */
export function formatRupees(value: number, fractionDigits = 2): string {
  return `₹${value.toLocaleString('en-IN', {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  })}`;
}

/** Shows dollar amounts in model text ("$48,320") as rupees ("₹48,320") for display only. */
export function toRupees(text: string): string {
  return text.replace(/\$(?=\s?\d)/g, '₹');
}
