export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}
export async function request<T = any>(path: string, body?: unknown, options: { signal?: AbortSignal } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(`/api${path}`, {
    credentials: 'same-origin', method: body === undefined ? 'GET' : 'POST',
    headers, signal: options.signal,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    const message = typeof result.error === 'string' ? result.error : result.error?.message;
    throw new ApiError(message || 'The request could not be completed.', response.status);
  }
  return result;
}
export function decode(value: any): any {
  if (typeof value !== 'string') return value;
  try { return JSON.parse(value); } catch { return value; }
}
const malaysiaTime = new Intl.DateTimeFormat('en-MY', {
  timeZone: 'Asia/Kuala_Lumpur', dateStyle: 'medium', timeStyle: 'medium',
});

export function localTime(value: any): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : malaysiaTime.format(date);
}
