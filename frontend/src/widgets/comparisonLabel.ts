/**
 * "vs July": what a comparison is called, written once for every widget.
 *
 * A label that already says "vs" (older specs wrote "vs. previous 30 days") is
 * not prefixed twice.
 */
export function versusLabel(label: string): string {
  const trimmed = label.trim();
  return /^vs\.?\s/i.test(trimmed) ? trimmed : `vs ${trimmed}`;
}
