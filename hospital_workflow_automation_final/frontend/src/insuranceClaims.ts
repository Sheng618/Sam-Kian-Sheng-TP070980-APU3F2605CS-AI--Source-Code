/** Convert typed MYR exactly; never round a fractional sen or unsafe integer. */
export function parseClaimAmount(value: string): number | null {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim());
  if (!match) return null;
  const sen = BigInt(match[1]) * 100n + BigInt((match[2] || '').padEnd(2, '0'));
  return sen > 0n && sen <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(sen) : null;
}

export function formatClaimAmount(sen: number): string {
  if (!Number.isSafeInteger(sen) || sen <= 0) return 'Amount unavailable';
  const exact = BigInt(sen);
  return `MYR ${exact / 100n}.${String(exact % 100n).padStart(2, '0')}`;
}
