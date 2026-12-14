import { useEffect, useId, useState, type FormEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { ArrowUpRight, Building2, Eye, EyeOff, ShieldCheck } from 'lucide-react';
import { ApiError, request } from './api';
import { Field } from './UI';

type Setup = {
  setup_required: boolean;
  roles: { id: string; label: string }[];
  min_password_length: number;
};

const createAccountHash = '#create-account';

function SignInForm({ username, onLogin }: { username: string; onLogin: () => Promise<void> }) {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    setPending(true);
    setError('');
    try {
      await request('/auth/login', { username: values.get('username'), password: values.get('password') });
      const password = form.elements.namedItem('password') as HTMLInputElement;
      password.value = '';
      await onLogin();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setPending(false);
    }
  }

  return <form onSubmit={submit} aria-busy={pending}>
    <Field label="Username"><input name="username" autoComplete="username" required defaultValue={username} /></Field>
    <Field label="Password"><input name="password" autoComplete="current-password" type="password" required /></Field>
    {error && <p role="alert" className="error">{error}</p>}
    <button className="button full" disabled={pending}>{pending ? 'Signing in…' : 'Enter workspace'}<ArrowUpRight size={17} /></button>
  </form>;
}

function PasswordField({ name, label, autoComplete, minLength, describedBy }: {
  name: string; label: string; autoComplete: string; minLength?: number; describedBy?: string;
}) {
  const id = useId();
  const [visible, setVisible] = useState(false);
  const Icon = visible ? EyeOff : Eye;
  return <div className="field account-password">
    <label htmlFor={id}>{label}</label>
    <div className="account-password-input">
      <input id={id} name={name} type={visible ? 'text' : 'password'} autoComplete={autoComplete}
        minLength={minLength} aria-describedby={describedBy} required />
      <button type="button" aria-label={`${visible ? 'Hide' : 'Show'} ${label.toLowerCase()}`} onClick={() => setVisible(!visible)}>
        <Icon size={16} aria-hidden="true" />
      </button>
    </div>
  </div>;
}

function ProvisionForm({ setup, onComplete }: {
  setup: Setup;
  onComplete: (message: string, username: string) => void;
}) {
  const initial = setup.setup_required;
  const minimum = setup.min_password_length;
  const helpId = useId();
  const roleId = useId();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = new FormData(event.currentTarget);
    const username = String(fields.get('username') ?? '');
    const password = String(fields.get('password') ?? '');
    const confirm_password = String(fields.get('confirm_password') ?? '');
    if (!username.trim()) {
      setError('Enter a username.');
      return;
    }
    if ([...password].length < minimum) {
      setError(`Use at least ${minimum} password characters.`);
      return;
    }
    if (password !== confirm_password) {
      setError('Passwords do not match.');
      return;
    }
    const account = { username, password, confirm_password };
    setPending(true);
    setError('');
    try {
      if (initial) {
        await request('/auth/setup', account);
        onComplete('Administrator created. Sign in to continue.', username);
      } else {
        await request('/auth/create-user', {
          ...account, role: fields.get('role'),
          admin_username: fields.get('admin_username'), admin_password: fields.get('admin_password'),
        });
        onComplete('Account created. Sign in with the new credentials.', username);
      }
    } catch (err) {
      if (initial && err instanceof ApiError && err.status === 409) {
        onComplete('Initial setup is already complete. Sign in to continue.', '');
      } else {
        setError((err as Error).message);
      }
    } finally {
      setPending(false);
    }
  }

  return <form onSubmit={submit} aria-busy={pending}>
    <fieldset className="account-inputs" disabled={pending}>
      <Field label="Username"><input name="username" autoComplete="section-new username" required /></Field>
      {!initial && <div className="field">
        <label htmlFor={roleId}>User role</label>
        <select id={roleId} name="role" defaultValue="" required>
          <option value="" disabled>Select a role</option>
          {setup.roles.map(role => <option key={role.id} value={role.id}>{role.label}</option>)}
        </select>
      </div>}
      <div className="account-password-fields">
        <PasswordField name="password" label="Password" autoComplete="section-new new-password" minLength={minimum} describedBy={helpId} />
        <PasswordField name="confirm_password" label="Confirm password" autoComplete="section-new new-password" />
      </div>
      <p id={helpId} className="account-password-help">Use at least {minimum} characters.</p>
      {!initial && <fieldset className="account-authorisation">
        <legend>Administrator authorisation</legend>
        <Field label="Administrator username"><input name="admin_username" autoComplete="section-admin username" required /></Field>
        <PasswordField name="admin_password" label="Administrator password" autoComplete="section-admin current-password" />
      </fieldset>}
    </fieldset>
    {error && <p role="alert" className="error">{error}</p>}
    <button className="button full" disabled={pending}>
      {pending ? 'Creating…' : initial ? 'Create administrator' : 'Create account'}<ArrowUpRight size={17} />
    </button>
  </form>;
}

export function AccountAccess({ onLogin }: { onLogin: () => Promise<void> }) {
  const { pathname, search, hash } = useLocation();
  const navigate = useNavigate();
  const [setup, setSetup] = useState<Setup>();
  const [statusUnavailable, setStatusUnavailable] = useState(false);
  const [checkAttempt, setCheckAttempt] = useState(0);
  const [confirmation, setConfirmation] = useState({ message: '', username: '' });

  useEffect(() => {
    const controller = new AbortController();
    void request<Setup>('/auth/setup', undefined, { signal: controller.signal }).then(
      result => { if (!controller.signal.aborted) setSetup(result); },
      () => { if (!controller.signal.aborted) setStatusUnavailable(true); },
    );
    return () => controller.abort();
  }, [checkAttempt]);

  const signIn = { pathname, search, hash: '' };
  const initial = setup?.setup_required;
  const creating = !!setup && !initial && hash === createAccountHash;
  const checking = !setup && !statusUnavailable;
  const title = initial ? 'First-time setup' : creating ? 'Create account' : 'Sign in';

  function complete(message: string, username: string) {
    setConfirmation({ message, username });
    setSetup(current => current && { ...current, setup_required: false });
    if (hash === createAccountHash) navigate(signIn, { replace: true });
  }

  return <main className="login">
    <section className="login-story">
      <div className="brand"><Building2 size={30} /><span>Hospital<br /><small>WORKFLOW AUTOMATION</small></span></div>
      <div><h1>One hospital.<br />Every step connected.</h1></div>
      <p className="login-footer">Synthetic data · Advisory results · Staff retain final control</p>
    </section>
    <section className="login-form" aria-labelledby={checking ? undefined : 'account-heading'}>
      <div className={creating ? 'login-card account-creation-card' : 'login-card'}>
        {checking ? <p role="status">Checking account setup…</p> : <>
          <h2 id="account-heading">{title}</h2>
          {setup && (initial || creating) ? <>
            {initial && <p className="account-intro">Create the initial administrator account.</p>}
            <ProvisionForm setup={setup} onComplete={complete} />
            {creating && <div className="account-nav"><Link to={signIn}>Return to sign in</Link></div>}
          </> : <>
            {confirmation.message && <div role="status" className="notice account-confirmation">{confirmation.message}</div>}
            <SignInForm username={confirmation.username} onLogin={onLogin} />
            <div className="account-nav">{statusUnavailable ? <>
              <span role="status">Account setup is unavailable.</span>
              <button className="text-button" type="button" onClick={() => {
                setStatusUnavailable(false);
                setCheckAttempt(attempt => attempt + 1);
              }}>Try again</button>
            </> : <>
              <span>Don't have an account?</span>
              <Link to={{ pathname, search, hash: createAccountHash }}>Create account</Link>
            </>}</div>
          </>}
        </>}
        <div className="login-scope"><ShieldCheck size={17} /><span>No diagnosis or treatment recommendations.</span></div>
      </div>
    </section>
  </main>;
}
