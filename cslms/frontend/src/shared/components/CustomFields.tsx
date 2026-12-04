/** Phase 7.1 — custom fields: inputs for create forms and the item card (workspace and portal). */
import { useEffect, useState } from "react";
import { api } from "../api/api";
import { ErrorBanner, useAsync } from "./ui";

export type FieldType = "text" | "long_text" | "number" | "date" | "select" | "multi_select" | "checkbox" | "url" | "user";
export interface FieldDef {
  id: string; key: string; label: string; help_text: string; field_type: FieldType; options: string[];
  applies_to: string[]; required_on_create: boolean; audience: "internal" | "customer"; customer_editable: boolean;
  position: number; is_active: boolean;
}
export interface ItemField extends Omit<FieldDef, "applies_to" | "position" | "project_id"> { value: unknown }
type Person = { id: string; display_name: string; kind: string; status: string };

export const FIELD_TYPES: Record<FieldType, string> = {
  text: "Short text", long_text: "Long text", number: "Number", date: "Date", select: "Single choice",
  multi_select: "Multiple choice", checkbox: "Checkbox", url: "Link (https)", user: "Staff member",
};

function useStaff(needed: boolean, orgId?: string) {
  return useAsync(() => (needed && orgId ? api<Person[]>(`/api/v1/users?organization_id=${orgId}&limit=100`)
    : Promise.resolve([] as Person[])), [needed, orgId]);
}

export function FieldInput({ def, value, onChange, staffOrgId }: {
  def: Pick<FieldDef, "key" | "label" | "field_type" | "options" | "help_text" | "required_on_create">;
  value: unknown; onChange: (v: unknown) => void; staffOrgId?: string;
}) {
  const staff = useStaff(def.field_type === "user", staffOrgId);
  const id = `cf-${def.key}`;
  const s = value == null ? "" : String(value);
  const label = <span>{def.label}{def.required_on_create ? " *" : ""}</span>;
  const help = def.help_text ? <small className="muted">{def.help_text}</small> : null;
  switch (def.field_type) {
    case "checkbox":
      return <label className="row"><input id={id} type="checkbox" checked={value === true}
        onChange={(e) => onChange(e.target.checked)} /> {label}{help}</label>;
    case "multi_select": {
      const cur = Array.isArray(value) ? (value as string[]) : [];
      return (
        <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend>{label}</legend>
          <div className="row">{def.options.map((o) => (
            <label key={o} className="row small"><input type="checkbox" checked={cur.includes(o)}
              onChange={(e) => onChange(e.target.checked ? [...cur, o] : cur.filter((x) => x !== o))} /> {o}</label>))}
          </div>{help}
        </fieldset>
      );
    }
    case "select":
      return <label className="field">{label}<select id={id} value={s} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">—</option>{def.options.map((o) => <option key={o} value={o}>{o}</option>)}</select>{help}</label>;
    case "user":
      return <label className="field">{label}<select id={id} value={s} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">—</option>
        {(staff.data ?? []).filter((u) => u.kind === "staff" && u.status === "active")
          .map((u) => <option key={u.id} value={u.id}>{u.display_name}</option>)}</select>{help}</label>;
    case "long_text":
      return <label className="field">{label}<textarea id={id} rows={3} maxLength={10000} value={s}
        onChange={(e) => onChange(e.target.value)} />{help}</label>;
    default: {
      const type = def.field_type === "number" ? "number" : def.field_type === "date" ? "date"
        : def.field_type === "url" ? "url" : "text";
      return <label className="field">{label}<input id={id} type={type} value={s} maxLength={def.field_type === "url" ? 2000 : 500}
        placeholder={def.field_type === "url" ? "https://" : undefined}
        onChange={(e) => onChange(def.field_type === "number" && e.target.value !== "" ? Number(e.target.value) : e.target.value)} />{help}</label>;
    }
  }
}

/** Fields for a create form. Customers get only fields they may fill in (the API hides internal ones). */
export function CreateFields({ projectId, itemType, values, onChange, customer, staffOrgId }: {
  projectId: string; itemType: string; values: Record<string, unknown>; onChange: (v: Record<string, unknown>) => void;
  customer?: boolean; staffOrgId?: string;
}) {
  const defs = useAsync(() => (projectId
    ? api<FieldDef[]>(`/api/v1/projects/${projectId}/fields?item_type=${itemType}`) : Promise.resolve([] as FieldDef[])),
    [projectId, itemType]);
  const shown = (defs.data ?? []).filter((d) => !customer || d.customer_editable);
  useEffect(() => {                                    // drop values of fields that no longer apply
    const keys = new Set(shown.map((d) => d.key));
    if (Object.keys(values).some((k) => !keys.has(k)))
      onChange(Object.fromEntries(Object.entries(values).filter(([k]) => keys.has(k))));
  }, [defs.data]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!shown.length) return null;
  return <>{shown.map((d) => (
    <div key={d.id} className={d.field_type === "long_text" || d.field_type === "multi_select" ? "full" : undefined}>
      <FieldInput def={d} value={values[d.key]} staffOrgId={staffOrgId}
        onChange={(v) => onChange({ ...values, [d.key]: v })} />
    </div>))}</>;
}

export function fieldDisplay(f: { field_type: FieldType; value: unknown }, people?: Record<string, string>): string {
  const v = f.value;
  if (v == null || v === "") return "—";
  if (Array.isArray(v)) return v.length ? v.join(", ") : "—";
  if (f.field_type === "checkbox") return v ? "Yes" : "No";
  if (f.field_type === "user") return people?.[String(v)] ?? "Staff member";
  return String(v);
}

/** Item card: shows values; staff (or customers, for customer-editable fields) can edit. */
export function ItemFieldsCard({ ticketKey, customer, canEdit, staffOrgId }: {
  ticketKey: string; customer?: boolean; canEdit: boolean; staffOrgId?: string;
}) {
  const f = useAsync(() => api<ItemField[]>(`/api/v1/tickets/${ticketKey}/fields`), [ticketKey]);
  const [edit, setEdit] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<unknown>(null);
  const staff = useStaff(!customer && (f.data ?? []).some((x) => x.field_type === "user"), staffOrgId);
  const people = Object.fromEntries((staff.data ?? []).map((u) => [u.id, u.display_name]));
  const items = f.data ?? [];
  if (!items.length) return null;
  const editable = items.filter((x) => x.is_active && (!customer || x.customer_editable));
  const save = () => {
    if (!edit) return;
    setError(null);
    api<ItemField[]>(`/api/v1/tickets/${ticketKey}/fields`, { method: "PUT", json: { values: edit } })
      .then(() => { setEdit(null); f.reload(); }, setError);
  };
  return (
    <section className="card stack" aria-labelledby={`cf-h-${ticketKey}`}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h2 id={`cf-h-${ticketKey}`} style={{ margin: 0 }}>Details</h2>
        {canEdit && editable.length > 0 && !edit && (
          <button className="btn btn-sm" onClick={() => setEdit(Object.fromEntries(editable.map((x) => [x.key, x.value])))}>Edit</button>)}
      </div>
      <ErrorBanner error={error} />
      {edit ? (
        <div className="stack">
          {editable.map((x) => <FieldInput key={x.id} def={x} value={edit[x.key]} staffOrgId={staffOrgId}
            onChange={(v) => setEdit({ ...edit, [x.key]: v })} />)}
          <div className="row"><button className="btn btn-sm btn-primary" onClick={save}>Save</button>
            <button className="btn btn-sm" onClick={() => setEdit(null)}>Cancel</button></div>
        </div>
      ) : (
        <dl className="meta">{items.map((x) => (
          <div key={x.id} style={{ display: "contents" }}>
            <dt>{x.label}{!customer && x.audience === "internal" && <span className="badge small" title="Not visible to customers"> internal</span>}</dt>
            <dd className={x.field_type === "long_text" ? "prewrap" : undefined}>
              {x.field_type === "url" && typeof x.value === "string"
                ? <a href={x.value} target="_blank" rel="noopener noreferrer">{x.value}</a> : fieldDisplay(x, people)}
            </dd>
          </div>))}
        </dl>
      )}
    </section>
  );
}
