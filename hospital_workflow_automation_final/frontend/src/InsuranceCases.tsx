import { useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ApiError, localTime, request } from './api';
import { Field, Panel, Records, Status } from './UI';
import { formatClaimAmount as formatPositiveAmount, parseClaimAmount } from './insuranceClaims';
import type { Row } from './types';
import type { WorkspaceProps } from './Workspaces';
import './insurance-cases.css';

const label = (value: string) => value.replaceAll('_', ' ');
const isoDay = (timestamp = Date.now()) => new Date(timestamp + 8 * 3600000).toISOString().slice(0, 10);
const money = (value: FormDataEntryValue | null) => /^0+(\.0{1,2})?$/.test(String(value || '').trim())
  ? 0 : parseClaimAmount(String(value || ''));
const formatClaimAmount = (value: number) => value === 0 ? 'MYR 0.00' : formatPositiveAmount(value);
const rm = (sen: number) => formatClaimAmount(sen).replace(/^MYR /, '');
const policyNames: Record<string, string> = {
  'SYN-POL-000': 'Standard',
  'SYN-POL-001': 'Expired',
  'SYN-POL-003': 'Restricted cover',
};

type Detail = {
  case: Row; primary: Row | null; gl_status: string; assessments: Row[]; applications: Row[];
  gl_review_window?: { valid_through: string; expired: boolean } | null;
  letters: Row[]; claim: Row | null; claim_items: Row[]; claim_review: Row[] | null;
  events: Row[]; clinical: Record<string, Row[]>; visits: Row[];
};
type Submit = (action: string, details: Row) => Promise<void>;
type SampleFields = Record<string, string | number>;

function fillFields(scope: ParentNode, fields: SampleFields) {
  for (const field of scope.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
    'input[name]:not([type="checkbox"]), select[name], textarea[name]',
  )) {
    const value = fields[field.name];
    if (value !== undefined && !field.value.trim()) field.value = String(value);
  }
}

const samplePolicy = 'SYN-POL-000';
const samplePatientId = () => `SYN-INS-DEMO-${crypto.randomUUID().toUpperCase()}`;
const samplePatientName = (id: string) => `Synthetic Insurance Demo ${id.slice(-8)}`;
const canFillIntake = (actor: WorkspaceProps['actor']) => ['admin', 'insurance'].includes(actor.role);
const singleStaffMember = (staff: Row[], role: string) => {
  const matches = staff.filter(row => row.role === role);
  return matches.length === 1 ? matches[0].username : '';
};

function Input({ name, title, value, optional = false, type = 'text' }: {
  name: string; title: string; value?: string | number; optional?: boolean; type?: string;
}) {
  return <Field label={title}><input name={name} defaultValue={value} type={type} maxLength={1000} required={!optional} /></Field>;
}
function Choice({ name, title, options, value }: {
  name: string; title: string; options: [string, string][]; value?: string;
}) {
  return <Field label={title}><select aria-label={title} required name={name} defaultValue={value ?? ''}>
    <option value="" disabled>Select</option>{options.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
  </select></Field>;
}
function Note({ name = 'reason', title = 'Reason', value = '', optional = false }) {
  return <Field label={title}><textarea name={name} maxLength={1000} defaultValue={value} required={!optional} /></Field>;
}
function Form({ children, send, sample }: {
  children: ReactNode;
  send: (data: FormData, action: string) => Promise<void>;
  sample?: (form: HTMLFormElement) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') || '';
    setBusy(true);
    setError('');
    try { await send(data, action); }
    catch (error) { setError(error instanceof Error ? error.message : 'The action could not be saved.'); }
    finally { setBusy(false); }
  };
  return <form className="insurance-form" onSubmit={submit}><fieldset disabled={busy}>
    {sample && <button type="button" className="button secondary" onClick={event => sample(event.currentTarget.form!)}>
      Fill sample fields
    </button>}
    {children}
  </fieldset>
    {error && <p role="alert" className="error">{error}</p>}</form>;
}
const options = (values: string[]): [string, string][] => values.map(value => [value, label(value)]);
const yesNo: [string, string][] = [['yes', 'Yes'], ['no', 'No']];
const read = (data: FormData) => Object.fromEntries(data);
const button = (title: string, action?: string, secondary = false) =>
  <button type="submit" value={action} className={secondary ? 'button secondary' : 'button'}>{title}</button>;

type IntakeProps = {
  p: WorkspaceProps; staff: Row[]; cases: Row[]; initialVisit?: Row; open: (id: string) => void;
  create: (details: Row) => Promise<void>;
};

function OfficerChoice({ staff, value }: { staff: Row[]; value?: string }) {
  return <Choice name="officer" title="Insurance officer" value={value} options={staff.filter(row => row.role === 'insurance')
    .map(row => [row.username, row.username])} />;
}

function PatientCaseForm({ p, staff, cases, patient, visits, initialVisit, open, create, sampleId }: IntakeProps & {
  patient?: Row; visits: Row[]; sampleId: string;
}) {
  const [intake, setIntake] = useState(visits.length ? 'admitted' : 'planned');
  const [visitId, setVisitId] = useState<string>(initialVisit?.encounter_id ?? (visits.length === 1 ? visits[0].encounter_id : ''));
  const [newId, setNewId] = useState(sampleId);
  const [member, setMember] = useState<string | null>(null);
  const [policy, setPolicy] = useState(sampleId ? samplePolicy : '');
  const patientId = patient?.patient_id || newId.trim();
  const visit = intake === 'planned' ? undefined : visits.find(row => row.encounter_id === visitId);
  const duplicate = visit && cases.find(row => row.encounter_id === visit.encounter_id
    && row.policy_id === policy && row.stage !== 'closed');
  const alreadyRegistered = !patient && p.state.patients?.some(row => row.patient_id === patientId);
  const hasDoctor = staff.some(row => row.role === 'doctor');
  const hasOfficer = p.actor.role === 'insurance' || staff.some(row => row.role === 'insurance');
  const doctor = singleStaffMember(staff, 'doctor');
  const officer = singleStaffMember(staff, 'insurance');
  const fillSample = (form: HTMLFormElement) => {
    const generatedId = patientId || samplePatientId();
    if (!patient && !patientId) setNewId(generatedId);
    setPolicy(value => value || samplePolicy);
    fillFields(form, { patient_name: samplePatientName(generatedId), hospital: 'SIM-HOSPITAL',
      admission_date: isoDay(), doctor, officer });
  };
  return <Form sample={canFillIntake(p.actor) && !duplicate ? fillSample : undefined} send={async data => {
    if (duplicate || alreadyRegistered || (intake !== 'planned' && !visit)) {
      throw new Error('Review the patient and visit before opening the case.');
    }
    await create({ ...read(data), patient_id: patientId, intake, ...(visit ? { encounter_id: visit.encounter_id } : {}),
      identity_verified: data.get('identity_verified') === 'on' });
  }}>
    {!patient && <>
      <Field label="Synthetic patient ID"><input required maxLength={1000} value={newId} onChange={event => {
        setNewId(event.target.value); setMember(null);
      }} /></Field>
      {alreadyRegistered && <p role="alert">This patient is already registered. Select them from Registered patient.</p>}
      <Input name="patient_name" title="Synthetic patient name" value={sampleId ? samplePatientName(sampleId) : undefined} />
    </>}
    <Field label="Intake"><select value={intake} onChange={event => setIntake(event.target.value)}>
      {(visits.length > 0 || intake !== 'planned') && <><option value="admitted">Admitted</option><option value="emergency">Emergency admission</option></>}
      <option value="planned">Before admission</option>
    </select></Field>
    {intake === 'planned' ? <Input name="admission_date" title="Planned admission" type="date" value={isoDay()} /> :
      <Field label="Visit"><select required value={visit?.encounter_id || ''} onChange={event => setVisitId(event.target.value)}>
        <option value="" disabled>Select a visit</option>
        {visits.map(row => <option key={row.encounter_id} value={row.encounter_id}>{localTime(row.started_at)} · {row.encounter_id}</option>)}
      </select></Field>}
    {intake === 'admitted' && <Input key={visitId} name="appointment_id" title="Elective appointment ID" optional />}
    <Input name="hospital" title="Hospital code" value="SIM-HOSPITAL" />
    <Field label="Synthetic policy"><select name="policy_id" required value={policy} onChange={event => setPolicy(event.target.value)}>
      <option value="" disabled>Select</option>{Object.entries(policyNames).map(([id, name]) =>
        <option key={id} value={id}>{id} · {name}</option>)}
    </select></Field>
    {duplicate ? <>
      <p role="status">This visit already has an open case for this policy.</p>
      <button type="button" className="button" onClick={() => open(duplicate.case_id)}>Open existing case</button>
    </> : <>
      <Field label="Member reference"><input name="member_ref" required maxLength={1000}
        value={member ?? (patientId ? `SYN-MEM-${patientId}` : '')} onChange={event => setMember(event.target.value)} /></Field>
      <Choice name="doctor" title="Attending doctor" value={sampleId ? doctor : undefined}
        options={staff.filter(row => row.role === 'doctor').map(row => [row.username, row.username])} />
      {p.actor.role !== 'insurance' && <OfficerChoice staff={staff} value={sampleId ? officer : undefined} />}
      {!hasDoctor && <p role="status">An active attending doctor is required to open a case.</p>}
      {!hasOfficer && <p role="status">An active insurance officer is required to open a case.</p>}
      <label className="insurance-check" key={JSON.stringify([patientId, intake, visitId])}>
        <input type="checkbox" name="identity_verified" required /> Verified synthetic identity</label>
      <button type="submit" className="button" disabled={alreadyRegistered || !hasDoctor || !hasOfficer || (intake !== 'planned' && !visit)}>Open insurance case</button>
    </>}
  </Form>;
}

function Intake(props: IntakeProps & { initialSampleId?: string }) {
  const { p, initialVisit, initialSampleId } = props;
  const [search, setSearch] = useState('');
  const [patientId, setPatientId] = useState<string | null>(initialSampleId ? null : initialVisit?.patient_id || '');
  const [useInitialVisit, setUseInitialVisit] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [sampleId, setSampleId] = useState(initialSampleId || '');
  const patients = p.state.patients || [];
  const patient = patients.find(row => row.patient_id === patientId);
  const matches = patients.filter(row => `${row.display_name} ${row.patient_id}`.toLowerCase().includes(search.trim().toLowerCase()));
  const visits = (p.state.encounters || []).filter(row => row.patient_id === patientId && row.status === 'open');
  const selectPatient = (id: string | null) => { setPatientId(id); setUseInitialVisit(false); setSampleId(''); };
  return <div className="staff-stack">
    {!initialSampleId && <div className="insurance-form"><fieldset disabled={submitting}>
      <Field label="Find patient by name or ID"><input type="search" value={search}
        onChange={event => { setSearch(event.target.value); selectPatient(''); }} /></Field>
      <Field label="Registered patient"><select value={patient?.patient_id || ''} onChange={event => selectPatient(event.target.value)}>
        <option value="" disabled>{matches.length ? 'Select a patient' : 'No matching patients'}</option>
        {matches.map(row => <option key={row.patient_id} value={row.patient_id}>{row.display_name} · {row.patient_id}</option>)}
      </select></Field>
      {!patient && patientId !== null && <div className="insurance-actions">
        <button className="button secondary" type="button" onClick={() => selectPatient(null)}>Patient not registered</button>
        {canFillIntake(p.actor) && <button className="button secondary" type="button" onClick={() => {
          selectPatient(null);
          setSearch('');
          setSampleId(samplePatientId());
        }}>Generate sample case</button>}
      </div>}
    </fieldset></div>}
    {(patient || patientId === null) && <PatientCaseForm key={JSON.stringify(patientId)} {...props} patient={patient} visits={visits} sampleId={sampleId}
      initialVisit={useInitialVisit ? initialVisit : undefined} create={async details => {
        setSubmitting(true);
        try { await props.create(details); } finally { setSubmitting(false); }
      }} />}
  </div>;
}

function ItemInputs({ claim, rows }: { claim: boolean; rows: Row[] }) {
  const [count, setCount] = useState(Math.max(rows.length, 1));
  return <div className="insurance-items">
    {Array.from({ length: count }, (_, index) => {
      const row = rows[index];
      return <div className="insurance-item" key={index}>
        <Input name="code" title={`Item ${index + 1} code`} value={row?.code} />
        {claim ? <>
          <Input name="service_date" title="Service date" value={row?.service_date || isoDay()} type="date" />
          <Input name="evidence_ref" title="Bill or clinical document reference" value={row?.evidence_ref} />
        </> : <>
          <Input name="item_label" title="Service or item" value={row?.label} />
          <Choice name="category" title="Category" value={row?.category} options={options(['service', 'procedure', 'medication', 'equipment', 'investigation'])} />
        </>}
        <Input name="amount" title={claim ? 'Billed amount (MYR)' : 'Estimated cost (MYR)'} value={row && rm(row.estimate_sen)} />
      </div>;
    })}
    <div className="insurance-actions">
      <button type="button" className="button secondary" disabled={count >= 40} onClick={() => setCount(count + 1)}>Add item</button>
      {count > 1 && <button type="button" className="button secondary" onClick={() => setCount(count - 1)}>Remove last item</button>}
    </div>
  </div>;
}

function formItems(data: FormData, claim: boolean) {
  return data.getAll('code').map((code, index) => {
    const amount = money(data.getAll('amount')[index]);
    if (!amount) throw new Error('Enter a positive amount for each item, with up to two decimal places.');
    return claim ? { item_code: code, billed_sen: amount, service_date: data.getAll('service_date')[index],
      evidence_ref: data.getAll('evidence_ref')[index] } : { code, estimate_sen: amount,
      label: data.getAll('item_label')[index], category: data.getAll('category')[index] };
  });
}

const assessmentFields = [
  ['diagnosis', 'Diagnosis or provisional diagnosis'], ['condition_code', 'Condition code'],
  ['clinical_condition', 'Current condition and stability'], ['admission_reason', 'Reason for admission'],
  ['treatment_plan', 'Treatment plan'], ['justification', 'Medical justification'], ['alternatives', 'Alternatives'],
];
const assessmentFlags = [['stable', 'Patient clinically stable'], ['necessary', 'Medically necessary'],
  ['appropriate', 'Reasonable and appropriate'], ['preexisting', 'Pre-existing condition']];
const responseLabel = 'Response to the information request or reconsideration';

function AssessmentForm({ detail, send, revising = false }: { detail: Detail; send: Submit; revising?: boolean }) {
  const saved = detail.assessments[0]?.content || {};
  const fillSample = (form: HTMLFormElement) => {
    fillFields(form, {
      diagnosis: 'Synthetic injury', condition_code: 'INJURY', severity: 'moderate',
      clinical_condition: 'Stable in this synthetic demonstration.', admission_reason: 'Observation after the sample procedure.',
      treatment_plan: 'Complete the sample procedure and observe before discharge.',
      justification: 'The procedure and observation are indicated in the fictional assessment.',
      alternatives: 'Conservative management was considered for the fictional case.',
      stable: 'yes', necessary: 'yes', appropriate: 'yes', preexisting: 'no', stay_days: 3,
      documents: `SYN-DOC-${detail.case.case_id}`, response: 'The sample assessment includes the supporting document reference and rationale.',
    });
    const items = form.querySelectorAll('.insurance-item');
    const data = new FormData(form);
    if (items.length === 1 && ['code', 'item_label', 'category', 'amount'].every(name => !data.get(name))) {
      fillFields(items[0], { code: 'PROC-A', item_label: 'Sample procedure', category: 'procedure', amount: '300.00' });
    }
  };
  return <Form sample={fillSample} send={async (data, action) => {
    const details: Row = read(data);
    assessmentFlags.forEach(([key]) => { details[key] = data.get(key) === 'yes'; });
    await send(action, { ...details, stay_days: Number(data.get('stay_days')), items: formItems(data, false),
      documents: String(data.get('documents') || '').split(',').map(s => s.trim()).filter(Boolean),
      observation_ids: data.getAll('observation_ids'), lab_ids: data.getAll('lab_ids') });
  }}>
    {assessmentFields.map(([key, title]) => <Note key={key} name={key} title={title} value={saved[key]}
      optional={['justification', 'alternatives'].includes(key)} />)}
    <Choice name="severity" title="Severity" value={saved.severity} options={options(['low', 'moderate', 'high', 'critical'])} />
    {assessmentFlags.map(([key, title]) => <Choice key={key} name={key} title={title} options={yesNo}
      value={typeof saved[key] === 'boolean' ? saved[key] ? 'yes' : 'no' : ''} />)}
    <Input name="stay_days" title="Expected stay (days)" type="number" value={saved.stay_days} />
    <Input name="documents" title="Supporting document references (comma separated)" value={saved.documents?.join(', ')} optional />
    {detail.case.stage === 'information' && <Note name="response" title={responseLabel} />}
    <p className="muted">Example item codes include WARD, PROC-A, LAB-A, MED-DEMO-A and EQUIP-A.</p>
    <ItemInputs claim={false} rows={saved.items || []} />
    {detail.clinical.risk?.[0] && <p>Latest risk advisory for coordination: {detail.clinical.risk[0].urgency}</p>}
    {!!(detail.clinical.observations?.length || detail.clinical.labs?.length) && <details><summary>Attach visit evidence</summary>
      {detail.clinical.observations?.map(row => <label className="insurance-check" key={row.observation_id}>
        <input type="checkbox" name="observation_ids" value={row.observation_id}
          defaultChecked={saved.clinical_sources?.some((source: Row) => source.observation_id === row.observation_id)} />
        {label(row.kind)} · {row.value} {row.unit} · {localTime(row.observed_at)}</label>)}
      {detail.clinical.labs?.map(row => <label className="insurance-check" key={row.result_id}>
        <input type="checkbox" name="lab_ids" value={row.result_id}
          defaultChecked={saved.clinical_sources?.some((source: Row) => source.result_id === row.result_id)} />
        {row.test_name} · {row.measurements?.readings
          ? row.measurements.readings.map((reading: Row) => `${reading.label} ${reading.value} ${reading.unit}`).join(' · ')
          : row.value == null ? 'Result unavailable' : `${row.value} ${row.unit || ''}`}</label>)}
    </details>}
    <div className="insurance-actions">
      {button(revising ? 'Submit revision' : 'Submit assessment', revising ? 'revise_assessment' : 'submit_assessment')}
      {!revising && button('Save draft', 'save_assessment', true)}
    </div>
  </Form>;
}

function issuedLetter(detail: Detail) {
  return detail.letters.find(row => row.application_id === detail.applications[0]?.application_id && !row.cancelled_on);
}

function sampleExposure(detail: Detail) {
  const letter = issuedLetter(detail);
  const lines: Row[] = letter?.content.lines || detail.applications[0]?.evaluation?.lines || [];
  const uncovered = lines.filter(line => line.estimate_sen > (letter ? line.authorized_sen : 0));
  return {
    estimate: uncovered.reduce((total, line) => total + line.estimate_sen - (letter ? line.authorized_sen : 0), 0),
    items: uncovered.map(line => `${line.label} (${line.code})`).join(', ').slice(0, 1000),
  };
}

function ClaimPreparation({ detail, send, title }: { detail: Detail; send: Submit; title: string }) {
  const [sample, setSample] = useState<{ revision: number; rows: Row[] }>({ revision: 0, rows: [] });
  const fillSample = (form: HTMLFormElement) => {
    fillFields(form, { claim_reference: `SYN-CLM-${detail.case.case_id}`, reason: 'Itemized charges for the synthetic treatment.' });
    const data = new FormData(form);
    const serviceDateField = form.querySelector<HTMLInputElement>('[name="service_date"]');
    if (data.getAll('code').length !== 1 || ['code', 'amount', 'evidence_ref'].some(name => data.get(name))
      || serviceDateField?.value !== serviceDateField?.defaultValue) return;
    const completedAt = Date.parse(detail.case.treatment_completed_at);
    if (!Number.isFinite(completedAt)) return;
    const completed = isoDay(completedAt);
    const admission = detail.case.admission_date;
    if (completed < admission) return;
    const letter = issuedLetter(detail);
    const validStart = letter && (letter.valid_from > admission ? letter.valid_from : admission);
    const validEnd = letter && (letter.valid_through < completed ? letter.valid_through : completed);
    const serviceDate = validStart && validEnd && validStart <= validEnd ? validEnd : completed;
    const items: Row[] = detail.assessments[0]?.content.items || [];
    if (items.length) setSample(previous => ({ revision: previous.revision + 1, rows: items.map((item, index) => ({
      code: item.code, estimate_sen: item.estimate_sen, service_date: serviceDate,
      evidence_ref: `SYN-BILL-${detail.case.case_id}-${index + 1}`,
    })) }));
  };
  return <Form sample={fillSample} send={data => send('prepare_claim', { ...read(data), items: formItems(data, true) })}>
    <Input name="claim_reference" title="Synthetic claim reference" /><Note title="Claim purpose" />
    <ItemInputs key={sample.revision} claim rows={sample.rows} />{button(title)}
  </Form>;
}

function PatientChoiceForm({ detail, send, title }: { detail: Detail; send: Submit; title: string }) {
  const [choice, setChoice] = useState('');
  const [costs, setCosts] = useState({ estimate: '', items: '' });
  const exposure = sampleExposure(detail);
  const fillSample = (form: HTMLFormElement) => {
    setChoice('self_pay');
    setCosts(value => ({ estimate: value.estimate || rm(exposure.estimate), items: value.items || exposure.items }));
    fillFields(form, { reason: 'The simulated patient accepts the stated out-of-pocket costs.' });
  };
  return <Form sample={exposure.estimate > 0 && (!choice || choice === 'self_pay') ? fillSample : undefined}
    send={data => send('patient_choice', {
      ...read(data), witnessed: data.get('witnessed') === 'on', elective: data.get('elective') === 'on',
      estimate_sen: money(data.get('estimate_sen')),
    })}>
    <Field label="Patient choice"><select aria-label="Patient choice" name="choice" required value={choice} onChange={event => setChoice(event.target.value)}>
      <option value="" disabled>Select</option><option value="self_pay">Accept uncovered costs or co-payment</option>
      <option value="reconsider">Request reconsideration</option><option value="alternative">Discuss an alternative</option>
      <option value="postpone">Decline or postpone elective treatment</option>
    </select></Field>
    {choice === 'self_pay' && <>
      <Field label="Estimated out-of-pocket amount (MYR)"><input name="estimate_sen" required maxLength={1000}
        value={costs.estimate} onChange={event => setCosts({ ...costs, estimate: event.target.value })} /></Field>
      <Field label="Services the patient agrees to self-pay"><textarea name="affected_items" required maxLength={1000}
        value={costs.items} onChange={event => setCosts({ ...costs, items: event.target.value })} /></Field>
    </>}
    {choice === 'postpone' && <label className="insurance-check"><input name="elective" type="checkbox" required /> Applies to elective treatment</label>}
    <Note title="Patient's stated decision" />
    <label className="insurance-check"><input name="witnessed" type="checkbox" required /> Witnessed the patient's decision</label>
    {button(title)}
  </Form>;
}

function GLDecisionForm({ detail, send }: { detail: Detail; send: Submit }) {
  const [choice, setChoice] = useState('');
  const [sampleEvidence, setSampleEvidence] = useState('');
  const window = detail.gl_review_window;
  const outcome: string | undefined = detail.applications[0]?.evaluation?.outcome;
  const requestInfo = 'additional_information_required';
  const decisions = [...new Set([window?.expired ? undefined : outcome, requestInfo, 'rejected'])]
    .filter(value => value !== undefined);
  const selected = decisions.includes(choice) ? choice : '';
  const fillSample = (form: HTMLFormElement) => {
    const suggested = window?.expired ? requestInfo : outcome;
    const evidence = window?.expired
      ? 'Confirm whether the patient is still admitted and update the expected stay if applicable.'
      : 'Provide the supporting document reference and medical justification.';
    if (!selected && suggested) setChoice(suggested);
    if (selected === requestInfo || (!selected && suggested === requestInfo)) setSampleEvidence(evidence);
    fillFields(form, {
      reason: window?.expired
        ? `The proposed authorization ended on ${window.valid_through}. The case needs updated information before approval.`
        : 'Reviewed the synthetic assessment and the recorded policy findings.',
      information_requested: evidence,
    });
  };
  return <>
    {window?.expired && <p role="status" className="error">
      The proposed authorization ended on {window.valid_through}. Request an updated assessment if the stay is ongoing.
    </p>}
    <Form sample={fillSample} send={data => send('decide_application', read(data))}>
      <Field label="Decision"><select aria-label="Decision" name="decision" required value={selected} onChange={event => setChoice(event.target.value)}>
        <option value="" disabled>Select</option>
        {decisions.map(value => <option key={value} value={value}>
          {window?.expired && value === requestInfo ? 'Request updated assessment' : label(value)}
        </option>)}
      </select></Field>
      <Note title="Decision justification" />
      {selected === requestInfo && <Note name="information_requested" title="Evidence needed from the doctor" value={sampleEvidence} />}
      {button('Confirm GL decision')}
    </Form>
    <Form send={() => send('refresh_application', { confirmed: true })}>{button('Refresh policy findings', undefined, true)}</Form>
  </>;
}

function CaseAction({ detail, send, username }: { detail: Detail; send: Submit; username: string }) {
  const [revisionForm, setRevisionForm] = useState(false);
  const [explanationEstimate, setExplanationEstimate] = useState<string>();
  const { primary, case: current, claim_review, visits } = detail;
  const action = primary?.action;
  if (!action) return null;
  if (action === 'submit_assessment' || revisionForm) return <AssessmentForm detail={detail} send={send} revising={revisionForm} />;
  if (action === 'finalize_assessment') return <div className="insurance-actions">
    <Form send={() => send(action, {})}>{button(primary.label)}</Form>
    <button className="button secondary" onClick={() => setRevisionForm(true)}>Revise assessment</button>
  </div>;
  if (action === 'link_visit') return <Form send={data => send(action, {
    encounter_id: data.get('encounter_id') || '', create_first: data.get('encounter_id') === 'first',
  })}>
    <Choice name="encounter_id" title="Admission" options={[
      ...visits.map((row): [string, string] => [row.encounter_id, `${localTime(row.started_at)} · ${row.encounter_id}`]),
      ['first', 'Register first visit'],
    ]} />{button(primary.label)}
  </Form>;
  if (action === 'prepare_claim') return <ClaimPreparation detail={detail} send={send} title={primary.label} />;
  if (action === 'patient_choice') return <PatientChoiceForm detail={detail} send={send} title={primary.label} />;
  if (action === 'review_claim' || action === 'decide_claim') return <>
    <Form sample={form => fillFields(form, { reason: 'Reviewed the itemized synthetic bill against the Guarantee Letter and policy limits.' })}
      send={async data => {
      const amounts = data.getAll('approved').map(money);
      if (amounts.some(value => value === null)) throw new Error('Enter a valid approved MYR amount for each line.');
      await send(action, { reason: data.get('reason'), approved_amounts: amounts });
    }}>
      {claim_review?.map(row => <Input key={row.position} name="approved"
        title={`${row.item_code} · ${row.service_date} · approved MYR (max ${rm(row.maximum_sen)})`} value={rm(row.maximum_sen)} />)}
      <Note />{button('Confirm claim decision')}
    </Form>
    <Form send={() => send('refresh_claim', { confirmed: true })}>{button('Refresh claim findings', undefined, true)}</Form>
  </>;
  if (action === 'decide_application') return <GLDecisionForm detail={detail} send={send} />;
  if (['submit_application', 'submit_claim', 'retry'].includes(action)) return <Form send={() => send(action, { confirmed: true })}>
    {button(primary.label)}
  </Form>;
  const sampleReasons: Record<string, string> = {
    stabilize: 'Stabilization recorded for the synthetic emergency admission.',
    complete_treatment: 'The simulated procedure and observation are complete.',
    explain: 'Explained the synthetic coverage decision and the estimated patient share.',
  };
  const sampleReason = sampleReasons[action];
  return <Form sample={sampleReason ? form => {
    if (action === 'explain') setExplanationEstimate(value => value || rm(sampleExposure(detail).estimate));
    fillFields(form, { reason: sampleReason });
  } : undefined} send={data => send(action, { ...read(data), estimate_sen: money(data.get('estimate_sen')),
    witnessed: data.get('agreement') === 'yes',
  })}>
    {action === 'propose_alternative' && <Input name="item_code" title="Alternative item code" />}
    {action === 'confirm_alternative' && <Choice name="agreement" title="Patient agreed to the proposed alternative" options={yesNo} />}
    {action === 'explain' && <Field label="Out-of-pocket estimate (MYR)"><input name="estimate_sen" required maxLength={1000}
      value={explanationEstimate ?? '0'} onChange={event => setExplanationEstimate(event.target.value)} /></Field>}
    <Note title={action === 'explain' ? 'What you explained to the patient' : 'Record details'} />
    {button(primary.label)}
    {action === 'complete_treatment' && username !== current.doctor && <p className="muted">Assigned to {current.doctor}</p>}
  </Form>;
}

function Letter({ letter }: { letter: Row }) {
  const value = letter.content;
  return <details className="insurance-letter"><summary>{letter.reference} · {label(letter.status)}</summary>
    <article className="insurance-print">
      <h2>Guarantee Letter</h2><p>Synthetic insurance simulation</p>
      <dl className="insurance-facts">
        {Object.entries({
          Reference: letter.reference, 'Case ID': value.case_id, Status: label(letter.status),
          Patient: `${value.patient_name} · ${value.patient_id}`, Policy: `${value.policy_id} · ${value.member_ref}`,
          Hospital: value.hospital, Admission: value.admission_date, Diagnosis: value.diagnosis,
          Validity: `${letter.valid_from} to ${letter.valid_through}`, Amount: formatClaimAmount(value.authorized_sen),
          'Patient co-payment': `${value.copay_percent}% of covered services`, Issuer: value.issuer,
          'Approved by': value.assessor, Issued: localTime(letter.issued_at),
          'Conditions and exclusions': `${value.reason} · ${value.terms.exclusions.join(', ')}`,
        }).map(([title, fact]) => <div key={title}><dt>{title}</dt><dd>{fact}</dd></div>)}
      </dl>
      {letter.cancellation_reason && <p>{letter.cancellation_reason} · {letter.cancelled_on}</p>}
      <Records rows={value.lines.map((row: Row) => ({ code: row.code, item: row.label,
        authorized: formatClaimAmount(row.authorized_sen), clause: label(row.clause) }))} />
    </article>
    <button className="button secondary" type="button" onClick={event => {
      const article = event.currentTarget.previousElementSibling;
      article?.classList.add('insurance-print-selected');
      try { window.print(); } finally { article?.classList.remove('insurance-print-selected'); }
    }}>Print letter</button>
  </details>;
}

function CaseDetails({ detail, send, actor, staff, onContinue }: {
  detail: Detail; send?: Submit; actor: WorkspaceProps['actor']; staff: Row[]; onContinue?: () => void;
}) {
  const { case: current, primary, applications, assessments, letters, claim, events, gl_status, claim_review } = detail;
  const application = applications[0];
  const assessment = assessments[0]?.content;
  const assignedOfficer = actor.role === 'insurance' && actor.username === current.officer;
  const currentLetter = letters.find(row => ['approved', 'conditionally_approved'].includes(row.status)
    && row.valid_from <= isoDay());
  return <div className="insurance-details">
    <Panel title={current.patient_name}>
      <dl className="insurance-facts">
        <div><dt>Patient</dt><dd>{current.patient_id}</dd></div>
        {(current.officer || current.stage !== 'closed') && <div><dt>Insurance officer</dt><dd>{current.officer || 'Awaiting assignment'}</dd></div>}
        <div><dt>Admission</dt><dd>{current.admission_date} · {current.encounter_id || 'Planned'}</dd></div>
        <div><dt>Policy</dt><dd>{current.policy_id} · {current.verification?.enrolled_on ? 'Member verified' : 'Membership unconfirmed'}</dd></div>
        <div><dt>Guarantee Letter</dt><dd><Status value={gl_status} /></dd></div>
        <div><dt>Claim</dt><dd>{claim ? <Status value={claim.status} /> : 'Not prepared'}</dd></div>
        {currentLetter && <div><dt>Direct billing authorized</dt><dd>{formatClaimAmount(currentLetter.content.authorized_sen)}</dd></div>}
      </dl>
      {onContinue && <button className="button secondary" onClick={onContinue}>Continue case</button>}
      {send && primary && <div className="insurance-primary"><h3>{primary.label}</h3><p>{primary.owner}{primary.overdue ? ' · Overdue' : ''}</p>
        {application?.decision?.information_requested && (current.stage === 'information' || current.stage === 'finalize_assessment') &&
          <p>{application.decision.information_requested}</p>}
        {primary.action === 'assign_officer' && actor.role === 'admin'
          ? staff.some(row => row.role === 'insurance')
            ? <Form send={data => send('assign_officer', { officer: data.get('officer') })}><OfficerChoice staff={staff} />{button('Assign insurance officer')}</Form>
            : <p>An active insurance officer is required for assignment.</p>
          : <CaseAction key={`${current.case_id}:${current.revision}`} detail={detail} send={send} username={actor.username} />}
      </div>}
      {current.stage === 'closed' && <Status value="closed" />}
      {send && assignedOfficer && current.stage !== 'closed' && <details className="insurance-more"><summary>Other case actions</summary>
        {!current.encounter_id && primary?.action !== 'link_visit' &&
          <CaseAction detail={{ ...detail, primary: { action: 'link_visit', label: 'Link admission' } }} send={send} username={actor.username} />}
        {letters.some(row => ['approved', 'conditionally_approved'].includes(row.status)) &&
          <Form send={data => send('cancel_letter', read(data))}><Note title="GL cancellation reason" />{button('Cancel GL', undefined, true)}</Form>}
        {['prepare_claim', 'await_admission', 'treatment'].includes(current.stage) &&
          <Form send={data => send('no_claim', read(data))}><Note title="Reason for closing without a claim" />{button('Close without a claim', undefined, true)}</Form>}
      </details>}
    </Panel>
    {assessment && <Panel title="Medical assessment" className="medical-assessment">
      <dl className="insurance-facts assessment-facts">
        <div><dt>Assessment status</dt><dd><Status value={assessments[0].status} /></dd></div>
        <div><dt>Severity</dt><dd>{assessment.severity}</dd></div>
        {assessmentFields.map(([key, title]) => <div key={key}><dt>{title}</dt><dd>{assessment[key] || 'Not recorded'}</dd></div>)}
        {assessmentFlags.map(([key, title]) => <div key={key}><dt>{title}</dt>
          <dd>{typeof assessment[key] === 'boolean' ? (assessment[key] ? 'Yes' : 'No') : 'Not recorded'}</dd></div>)}
        {assessment.response && <div><dt>{responseLabel}</dt><dd>{assessment.response}</dd></div>}
        <div><dt>Supporting document references</dt><dd>{assessment.documents?.join(', ') || 'Not recorded'}</dd></div>
        <div><dt>Expected stay</dt><dd>{assessment.stay_days} {assessment.stay_days === 1 ? 'day' : 'days'}</dd></div>
        <div><dt>Total estimated cost</dt><dd>{formatClaimAmount(assessment.estimated_sen)}</dd></div>
      </dl>
      <Records rows={assessment.items.map((item: Row) => ({ Code: item.code, 'Service or item': item.label,
        Category: item.category, 'Estimated cost (MYR)': rm(item.estimate_sen) }))} />
    </Panel>}
    {!!applications.length && <Panel title="Pre-authorization">
      {applications.map(row => <details key={row.application_id} open={row === application || undefined}>
        <summary>Round {row.round} · {label(row.status)}</summary>
        {row.decision && <p>{row.decision.reason} · {row.decision.assessor} · {localTime(row.decision.decided_at)}</p>}
        {row.evaluation && <>
          <p>Policy version {row.evaluation.policy_version ?? 'unverified'} · {label(row.evaluation.outcome)} · {formatClaimAmount(row.evaluation.authorized_sen)}</p>
          <Records columns={['condition', 'result', 'evidence']}
            rows={row.evaluation.findings.map((line: Row) => ({ condition: label(line.clause), result: line.passed ? 'Met' : 'Review', evidence: line.evidence }))} />
          <Records rows={row.evaluation.lines.map((line: Row) => ({ item: line.label, code: line.code,
            authorized: formatClaimAmount(line.authorized_sen), 'patient co-payment': formatClaimAmount(line.copay_sen), condition: label(line.clause) }))} />
        </>}
      </details>)}
    </Panel>}
    {!!letters.length && <Panel title="Guarantee Letters">{letters.map(letter => <Letter key={letter.reference} letter={letter} />)}</Panel>}
    {claim && <Panel title="Final claim">
      <p>{claim.claim_reference} · {formatClaimAmount(claim.amount_sen)} · <Status value={claim.status} /></p>
      {claim.settlement && <p>Approved {formatClaimAmount(claim.settlement.approved_sen)} · Rejected {formatClaimAmount(claim.settlement.rejected_sen)} · Patient responsibility {formatClaimAmount(claim.settlement.patient_sen)}</p>}
      <Records rows={(claim.settlement?.lines || claim_review || detail.claim_items).map((row: Row) => ({
        item: row.item_code, service_date: row.service_date, billed: formatClaimAmount(row.billed_sen),
        reference: row.evidence_ref, authorized: row.gl_reference || '—', findings: row.flags?.map(label).join(', ') || '—',
        ...(row.approved_sen === undefined ? {} : { approved: formatClaimAmount(row.approved_sen), patient: formatClaimAmount(row.patient_sen) }),
      }))} />
      {claim.settlement && <p>{claim.settlement.reason} · {claim.decided_by} · {localTime(claim.decided_at)}</p>}
    </Panel>}
    <Panel title="Case timeline"><ol className="insurance-timeline">{events.map(row => <li key={row.event_id}>
      <strong>{row.payload.label || label(row.kind)}</strong> · <time dateTime={row.recorded_at}>{localTime(row.recorded_at)}</time>
      <div>{row.actor} → {row.recipient}{row.status !== 'completed' && ` · ${row.status}`}</div>
      {(row.payload.reason || row.payload.result?.statement) && <p>{row.payload.result?.statement || row.payload.reason}</p>}
      {row.payload.result?.choice && <p>{label(row.payload.result.choice)} · {row.payload.result.patient_id}
        {row.payload.result.estimate_sen !== undefined && ` · ${formatClaimAmount(row.payload.result.estimate_sen)} · ${row.payload.result.affected_items}`}</p>}
      {typeof row.payload.result?.listed_in_policy === 'boolean' && <p>{row.payload.result.item_code} · {row.payload.result.listed_in_policy ? 'Listed in policy' : 'Outside listed benefits'}</p>}
    </li>)}</ol></Panel>
  </div>;
}

type SavedCommand = { operation: string; args: Row };
type CaseResult = {
  case_id: string; patient_id: string; patient_name: string; encounter_id: string | null;
  admission_date: string; stage: string; updated_at: string; policy_id: string; intake: string;
  next_action: { label: string; owner: string } | null;
  gl_status: string; gl_authorized_sen: number | null; claim_status: string | null;
  claim_approved_sen: number | null; claim_patient_sen: number | null;
};

const historyMoney = (sen: number | null) => sen == null ? '—' : `RM${rm(sen)}`;
const resultColumns = ['Visit', 'GL outcome', 'GL authorized', 'Claim outcome', 'Claim approved', 'Patient responsibility', 'Updated'];

function resultValues(row: CaseResult) {
  return [
    row.encounter_id || `Planned · ${row.admission_date}`,
    <Status value={row.gl_status === 'pending_assessment' ? 'Awaiting decision' : row.gl_status} />,
    historyMoney(row.gl_authorized_sen),
    <Status value={row.claim_status === 'submitted' ? 'Awaiting decision' : row.claim_status || 'Not prepared'} />,
    historyMoney(row.claim_approved_sen),
    historyMoney(row.claim_patient_sen),
    localTime(row.updated_at),
  ];
}

function CaseResults({ cases, id, open }: { cases?: CaseResult[]; id: string; open: (id: string) => void }) {
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('all');
  const query = search.trim().toLowerCase();
  const visible = cases?.filter(row => (filter === 'all' || (row.stage === 'closed') === (filter === 'closed'))
    && [row.patient_name, row.patient_id, row.encounter_id].some(value => value?.toLowerCase().includes(query)));
  return <Panel>
    <div className="insurance-history-filters">
      <Field label="Search by patient or visit"><input type="search" value={search} onChange={e => setSearch(e.target.value)} /></Field>
      <Field label="Case status"><select value={filter} onChange={e => setFilter(e.target.value)}>
        <option value="all">All</option><option value="open">Open</option><option value="closed">Closed</option>
      </select></Field>
    </div>
    {visible?.length ? <div className="table-wrap insurance-results-table" tabIndex={0} role="region" aria-label="Insurance case results">
      <table role="table"><thead role="rowgroup"><tr role="row">
        <th scope="col">Patient</th>{resultColumns.map(title => <th key={title} scope="col">{title}</th>)}
      </tr></thead><tbody role="rowgroup">{visible.map(row => <tr role="row" key={row.case_id} className={id === row.case_id ? 'selected' : undefined}>
        <th scope="row" role="rowheader"><button className="text-button" aria-pressed={id === row.case_id} onClick={() => open(row.case_id)}>
          {row.patient_name}</button><small>{row.patient_id}</small></th>
        {resultValues(row).map((value, index) => <td role="cell" key={resultColumns[index]}>
          <span className="insurance-result-label" aria-hidden>{resultColumns[index]}</span>{value}
        </td>)}
      </tr>)}</tbody></table>
    </div> : visible && <p className="empty">{cases?.length ? 'No cases match these filters.' : 'No case results yet.'}</p>}
  </Panel>;
}

type PolicyReferenceData = {
  example: { admission_date: string; code: string; estimate_sen: number };
  policies: {
    policy_id: string; version: number; start: string; end: string; copay_percent: number;
    annual_sen: number; lifetime_sen: number; waiting_days: number; network: string[];
    example: { outcome: string; policy_expired: boolean; authorized_sen: number; patient_sen: number };
  }[];
};

const policyColumns = ['Validity', 'Co-payment', 'Annual limit', 'Lifetime limit', 'Example GL outcome'];
const policyDate = new Intl.DateTimeFormat('en-MY', { dateStyle: 'medium', timeZone: 'UTC' });
const formatPolicyDate = (value: string) => policyDate.format(new Date(value));

function PolicyReference({ actorKey }: { actorKey: string[] }) {
  const query = useQuery({
    queryKey: ['insurance-policies', ...actorKey],
    queryFn: ({ signal }) => request<PolicyReferenceData>('/insurance/policies', undefined, { signal }),
    retry: false,
  });
  const data = query.data;
  const terms = data?.policies.map(policy =>
    `${policy.waiting_days}-day waiting period · Hospital network: ${policy.network.join(', ')}`) || [];
  const commonTerms = terms.length > 0 && terms.every(term => term === terms[0]);
  return <Panel title="Policy comparison" className="insurance-policy-reference">
    <p>Fictional policies for the insurance simulation.</p>
    {query.isPending && <p role="status">Loading policies…</p>}
    {query.error && <p role="alert" className="error">Could not load policy reference. {query.error.message}</p>}
    {data && (data.policies.length ? <>
      <p className="muted">Example: RM{rm(data.example.estimate_sen)} {data.example.code} procedure on {formatPolicyDate(data.example.admission_date)}.
        {' '}Assumes verified membership, complete supporting evidence, and the full policy balance available.</p>
      <div className="table-wrap insurance-results-table" role="region" tabIndex={0} aria-label="Insurance policy comparison">
        <table role="table" aria-label="Insurance policy comparison"><thead role="rowgroup"><tr role="row">
          <th scope="col">Policy</th>{policyColumns.map(title => <th key={title} scope="col">{title}</th>)}
        </tr></thead><tbody role="rowgroup">{data.policies.map(policy => {
          const example = policy.example;
          const values = [
            `${formatPolicyDate(policy.start)} to ${formatPolicyDate(policy.end)}`,
            `${policy.copay_percent}%`,
            `RM${rm(policy.annual_sen)}`,
            `RM${rm(policy.lifetime_sen)}`,
            <><Status value={example.outcome} />
              <div>{example.policy_expired ? 'Policy expired · ' : ''}RM{rm(example.authorized_sen)} authorized</div>
              {example.authorized_sen > 0 && <div>RM{rm(example.patient_sen)} estimated patient share</div>}</>,
          ];
          return <tr role="row" key={policy.policy_id}>
            <th scope="row" role="rowheader">
              <strong>{policyNames[policy.policy_id] || policy.policy_id}</strong>
              <small>{policy.policy_id} · Version {policy.version}</small>
            </th>
            {values.map((value, index) => <td role="cell" key={policyColumns[index]}>
              <span className="insurance-result-label" aria-hidden>{policyColumns[index]}</span>{value}
            </td>)}
          </tr>;
        })}</tbody></table>
      </div>
      {commonTerms ? <p className="muted">{terms[0]}</p> :
        <ul>{data.policies.map((policy, index) => <li key={policy.policy_id}>{policy.policy_id} · {terms[index]}</li>)}</ul>}
    </> : <p className="empty">No policies available.</p>)}
  </Panel>;
}

export function InsuranceCases({ p, historicalRecord }: { p: WorkspaceProps; historicalRecord?: ReactNode }) {
  const selected = p.insuranceRecord || '';
  const policyLink = selected === 'policies';
  const visitIntake = selected.startsWith('new:');
  const historyLink = selected.startsWith('history:');
  const initialVisitId = visitIntake ? selected.slice(4) : '';
  const initialVisit = (p.state.encounters || []).find(row => row.encounter_id === initialVisitId && row.status === 'open');
  const canCreate = ['admin', 'nurse', 'insurance'].includes(p.actor.role);
  const actorKey = [p.actor.username, p.actor.role];
  const [intakeDraft, setIntakeDraft] = useState<{ sampleId?: string } | null>(null);
  const [viewHistory, setViewHistory] = useState(false);
  const id = policyLink || visitIntake || historicalRecord ? '' : historyLink ? selected.slice('history:'.length) : selected;
  const queue = useQuery({
    queryKey: ['insurance-cases', ...actorKey],
    enabled: !policyLink,
    queryFn: ({ signal }) => request<{ cases: CaseResult[]; staff: Row[] }>('/insurance/cases', undefined, { signal }),
    refetchInterval: 3000,
  });
  const detail = useQuery({
    queryKey: ['insurance-case', ...actorKey, id], enabled: Boolean(id), refetchInterval: 3000,
    queryFn: ({ signal }) => request<Detail>(`/insurance/cases/${encodeURIComponent(id)}`, undefined, { signal }),
  });
  const activeCases = queue.data?.cases.filter(row => row.stage !== 'closed') || [];
  const closed = detail.data?.case.stage === 'closed' || queue.data?.cases.some(row => row.case_id === id && row.stage === 'closed');
  const history = Boolean(historicalRecord || historyLink || closed || (!selected && viewHistory));
  const showIntake = canCreate && Boolean(visitIntake || intakeDraft);
  const open = (next: string) => { setIntakeDraft(null); p.onNavigate('insurance', next); };
  const switchView = (next: boolean) => {
    if (!policyLink && next === history) return;
    setIntakeDraft(null);
    setViewHistory(next);
    p.onNavigate('insurance', id && (next || !closed) ? (next ? `history:${id}` : id) : undefined);
  };
  const key = `hwa:insurance:${JSON.stringify(actorKey)}`;
  const [pending, setPending] = useState<SavedCommand | null>(() => {
    try { return JSON.parse(sessionStorage.getItem(key) || 'null'); } catch { return null; }
  });
  const inFlight = useRef(false);
  const run = async (command: SavedCommand) => {
    if (inFlight.current) throw new Error('Wait for the current action to finish.');
    inFlight.current = true;
    sessionStorage.setItem(key, JSON.stringify(command));
    try {
      const result = await p.run(command.operation, command.args);
      setPending(null);
      sessionStorage.removeItem(key);
      await Promise.all([queue.refetch(), id ? detail.refetch() : undefined]);
      if (command.operation === 'create_insurance_case') open(result);
    } catch (error) {
      if (error instanceof ApiError && error.status < 500) {
        setPending(null);
        sessionStorage.removeItem(key);
        if (command.operation === 'create_insurance_case') await queue.refetch();
        else if (id && error.status === 409) await detail.refetch();
      } else {
        setPending(command);
      }
      throw error;
    } finally {
      inFlight.current = false;
    }
  };
  const update: Submit = (action, details) => run({ operation: 'update_insurance_case', args: {
    case_id: id, revision: detail.data!.case.revision, action, details, command_id: crypto.randomUUID(),
  } });
  const loadDetail = detail.error ? <p role="alert" className="error">{detail.error.message}</p> : id ? <p>Loading case…</p> : null;
  return <>
    <div className="tabs" role="tablist" aria-label="Insurance views">
      <button type="button" role="tab" aria-selected={!policyLink && !history} className={!policyLink && !history ? 'active' : ''} onClick={() => switchView(false)}>Cases</button>
      <button type="button" role="tab" aria-selected={history} className={history ? 'active' : ''} onClick={() => switchView(true)}>Results &amp; history</button>
      <button type="button" role="tab" aria-selected={policyLink} className={policyLink ? 'active' : ''} onClick={() => {
        if (policyLink) return;
        setIntakeDraft(null);
        p.onNavigate('insurance', 'policies');
      }}>Policy reference</button>
    </div>
    <div role="tabpanel">
    {policyLink ? <PolicyReference actorKey={actorKey} /> : history ? <div className="insurance-details">
      {queue.error && <p role="alert" className="error">{queue.error.message}</p>}
      {historicalRecord ? <>
        <div><button className="button secondary" onClick={() => {
          setViewHistory(true);
          p.onNavigate('insurance');
        }}>Back to case results</button></div>
        {historicalRecord}
      </> : <CaseResults cases={queue.data?.cases} id={id} open={next => open(`history:${next}`)} />}
      {detail.data ? <CaseDetails detail={detail.data} actor={p.actor} staff={[]}
        onContinue={closed ? undefined : () => open(id)} /> : loadDetail}
    </div> : <div className="insurance-workspace">
    <Panel title="Insurance cases">
      <p className="muted">Synthetic insurance simulation</p>
      {canCreate && <div className="insurance-actions">
        <button className="button secondary" onClick={() => {
          if (visitIntake) p.onNavigate('insurance');
          setIntakeDraft(showIntake ? null : {});
        }}>{showIntake ? 'Close intake' : 'New case'}</button>
        {!showIntake && canFillIntake(p.actor) && <button className="button secondary" onClick={() => {
          setIntakeDraft({ sampleId: samplePatientId() });
          if (selected) p.onNavigate('insurance');
        }}>Generate sample case</button>}
      </div>}
      {queue.error && <p role="alert" className="error">{queue.error.message}</p>}
      {!!activeCases.length && <div className="insurance-queue">
        {activeCases.map(row => <button key={row.case_id} type="button" aria-pressed={id === row.case_id}
          onClick={() => open(row.case_id)}>
          <strong>{row.patient_name}</strong><span>{row.encounter_id ? localTime(row.updated_at) : 'Before admission'}</span>
          <span>{row.next_action?.label} · {row.next_action?.owner}</span>
        </button>)}
      </div>}
      {queue.data && !activeCases.length && <p>No open cases.</p>}
    </Panel>
    {pending ? <Panel title="Confirm saved action"><p>Retry the saved request with its original details.</p>
      <Form send={() => run(pending)}>{button('Retry saved action')}</Form>
    </Panel> : showIntake ? <Panel title="Open insurance case">
      {visitIntake && !initialVisit && <p role="status">The selected visit is no longer open. Choose a patient to continue.</p>}
      {queue.data ? <Intake key={initialVisitId} p={p} staff={queue.data.staff} cases={queue.data.cases} open={open}
        initialVisit={initialVisit} initialSampleId={intakeDraft?.sampleId} create={details =>
          run({ operation: 'create_insurance_case', args: { case_id: crypto.randomUUID(), details } })} />
        : !queue.error && <p>Loading intake…</p>}
    </Panel> : detail.data ? <CaseDetails detail={detail.data} send={update} actor={p.actor} staff={queue.data?.staff || []} />
      : loadDetail}
    </div>}
    </div>
  </>;
}

