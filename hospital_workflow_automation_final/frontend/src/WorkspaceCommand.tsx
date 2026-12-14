import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { Evidence, useDraft } from './UI';
import type { Row } from './types';
import type { WorkspaceProps } from './Workspaces';

export const scoped = (p: WorkspaceProps, key: string) => `staff:${p.actor.username}:${p.actor.role}:main:${key}`;
export const encounterFormKey = (name: string, encounter: Row) => `${name}:${JSON.stringify([encounter.patient_id, encounter.encounter_id])}`;
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value));

type SavedOperation = { id: string; startedAt: string; payload: Row | null; done: boolean };
const pendingEncounterOperations = new Set<string>();
const encounterOperationSettled = 'hwa:encounter-operation-settled';
const newOperation = (): SavedOperation => ({ id: crypto.randomUUID(), startedAt: new Date().toISOString(), payload: null, done: false });

function storedOperation(storageKey: string): SavedOperation | null {
  try { return JSON.parse(sessionStorage.getItem(storageKey) || 'null'); }
  catch { return null; }
}

/** Keep the command and its original payload together after an ambiguous response. */
export function useOperation(p: WorkspaceProps, key: string, operation: string, idField?: string, encounter?: Row) {
  const commandKey = scoped(p, `command:${encounter ? encounterFormKey(key, encounter) : key}`);
  const storageKey = `hwa:draft:${commandKey}`;
  const [saved, setSaved] = useDraft<SavedOperation>(commandKey, () => {
    if (encounter && idField) {
      const legacy = storedOperation(`hwa:draft:${scoped(p, `command:${key}`)}`);
      if (legacy?.payload && typeof legacy.id === 'string' && legacy.payload[idField] === legacy.id &&
          legacy.payload.patient_id === encounter.patient_id && legacy.payload.encounter_id === encounter.encounter_id) {
        return legacy;
      }
    }
    return newOperation();
  });
  const [busy, setBusy] = useState(() => Boolean(encounter && pendingEncounterOperations.has(storageKey)));
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const encounterBound = Boolean(encounter);
  useEffect(() => {
    if (!encounterBound) return;
    const onSettled = (event: Event) => {
      const { key: settledKey, error: submittedError } = (event as CustomEvent<{ key: string; error: string }>).detail;
      if (settledKey !== storageKey) return;
      const operation = storedOperation(storageKey);
      if (operation) setSaved(operation);
      setBusy(false);
      setError(submittedError);
    };
    window.addEventListener(encounterOperationSettled, onSettled);
    // An unmounted form can settle between reading the command and subscribing.
    const retained = storedOperation(storageKey);
    if (retained?.id === saved.id && retained.done !== saved.done) setSaved(retained);
    setBusy(pendingEncounterOperations.has(storageKey));
    return () => window.removeEventListener(encounterOperationSettled, onSettled);
  }, [encounterBound, storageKey]);
  async function submit(args: Row, onResult?: (value: any) => void) {
    if (busy || (encounterBound && pendingEncounterOperations.has(storageKey))) return;
    const payload = saved.payload || clone({ ...args, ...(idField ? { [idField]: saved.id } : {}) });
    const submitted = { ...saved, payload };
    let persistsInSession = false;
    if (encounterBound) {
      pendingEncounterOperations.add(storageKey);
      try {
        sessionStorage.setItem(storageKey, JSON.stringify(submitted));
        persistsInSession = true;
      } catch { /* keep the command in memory while mounted */ }
    }
    setSaved(submitted); setBusy(true); setError(''); setMessage('');
    let submittedError = '';
    try {
      const result = await p.run(operation, payload);
      const completed = { ...submitted, done: true };
      if (persistsInSession) {
        // The submitting form may have unmounted. Update only its retained command.
        if (storedOperation(storageKey)?.id === submitted.id) {
          try { sessionStorage.setItem(storageKey, JSON.stringify(completed)); }
          catch { setSaved(completed); }
        }
      } else {
        setSaved(completed);
      }
      setMessage('Saved. The displayed records will refresh from the database.');
      onResult?.(result);
    } catch (err) {
      submittedError = err instanceof Error ? err.message : String(err);
      setError(submittedError);
    } finally {
      if (encounterBound) {
        pendingEncounterOperations.delete(storageKey);
        window.dispatchEvent(new CustomEvent(encounterOperationSettled, { detail: { key: storageKey, error: submittedError } }));
      }
      setBusy(false);
    }
  }
  function reset() { setSaved(newOperation()); setError(''); setMessage(''); }
  return { ...saved, busy, error, message, submit, reset, locked: Boolean(saved.payload) };
}
type Command = ReturnType<typeof useOperation>;
export function CommandForm({ cmd, label, children, onSubmit, newLabel = 'Start a new request', disabled = false, submitDisabled = false }: { cmd: Command; label: string; children?: ReactNode; onSubmit: () => void; newLabel?: string; disabled?: boolean; submitDisabled?: boolean }) {
  const submit = (e: FormEvent) => { e.preventDefault(); onSubmit(); };
  return <form className="staff-form" onSubmit={submit}>
    <fieldset disabled={cmd.busy || cmd.locked || disabled}>{children}</fieldset>
    {cmd.locked && <p className="muted command-note">The submitted payload is retained for exact replay. Start a new request before editing.</p>}
    <div className="staff-actions"><button className="button" disabled={cmd.busy || disabled || submitDisabled || cmd.done} type="submit">{cmd.busy ? 'Saving…' : cmd.done ? 'Saved' : cmd.locked ? 'Retry identical submission' : label}</button>
      <button className="button secondary" type="button" disabled={cmd.busy} onClick={cmd.reset}>{newLabel}</button></div>
    {cmd.error && <div className="error" role="alert">{cmd.error}</div>}{(cmd.message || cmd.done) && <div className="notice" role="status">{cmd.message || 'This command has been saved.'}</div>}
    <details className="command-reference"><summary>Submission reference</summary><code>{cmd.id}</code></details>
    {cmd.payload && <Evidence value={cmd.payload} title="Retained submitted payload" />}
  </form>;
}
