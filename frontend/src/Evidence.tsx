import { useRef, useState } from "react";
import {
  ScanLine,
  Upload,
  FileCheck2,
  Check,
  ShieldCheck,
  Camera,
  AlertTriangle,
} from "lucide-react";
import { api, imageForm, inr } from "./api";
import type { Session, Field, PO } from "./types";

type Props = {
  samplesEnabled: boolean;
  session: Session;
  po: PO | undefined;
  busy: boolean;
  run: (task: () => Promise<void>) => void;
  update: (session: Session) => void;
};
export function Evidence({
  samplesEnabled,
  session,
  po,
  busy,
  run,
  update,
}: Props) {
  const invoiceInput = useRef<HTMLInputElement>(null),
    damageInput = useRef<HTMLInputElement>(null);
  const [values, setValues] = useState<Record<string, string>>({}),
    [active, setActive] = useState<string | null>(null),
    [damageSku, setDamageSku] = useState("");
  const locked = ![
    "INTAKE",
    "INVOICE_EXTRACTED",
    "VOICE_CLARIFICATION_NEEDED",
  ].includes(session.state);
  const invoice = session.data.invoice;
  const balanceSample =
    po?.id === "PO-2026-8860" &&
    po.lines.length === 1 &&
    po.lines[0].sku === "SKU-OIL-1L-CTN" &&
    Number(po.lines[0].remaining) === 2;
  const variances =
    invoice?.line_items.flatMap((line) => {
      const ordered = po?.lines.find((p) => p.sku === line.sku.value);
      return ordered && Number(line.unit_rate.value) > Number(ordered.unit_rate)
        ? [
            {
              sku: String(line.sku.value),
              invoice: String(line.unit_rate.value),
              po: ordered.unit_rate,
            },
          ]
        : [];
    }) || [];
  const allFields: [string, Field][] = invoice
    ? [
        ...(
          [
            "invoice_number",
            "invoice_date",
            "vendor_name",
            "gstin",
            "lot_number",
          ] as const
        ).map(
          (key) =>
            [
              key,
              invoice[key] ?? { value: "", confidence: 0, bbox: [0, 0, 0, 0] },
            ] as [string, Field],
        ),
        ...invoice.line_items.flatMap((line, i) =>
          Object.entries(line).map(
            ([name, field]) =>
              [`line_items.${i}.${name}`, field] as [string, Field],
          ),
        ),
      ]
    : [];
  async function upload(
    kind: "invoice" | "damage-photo",
    demo: boolean,
    file?: File,
    balance = false,
  ) {
    const form = imageForm(demo, file);
    if (balance) form.append("balance_demo", "true");
    if (kind === "damage-photo")
      form.append(
        "sku",
        damageSku ||
          session.data.proposal?.sku ||
          session.data.invoice?.line_items[0].sku.value.toString() ||
          "",
      );
    update(
      await api<Session>(`/sessions/${session.id}/${kind}`, {
        method: "POST",
        body: form,
      }),
    );
    setValues({});
  }
  async function verify() {
    const edits = Object.fromEntries(
      allFields
        .filter(([key, field]) => key in values || field.confidence < 0.85)
        .map(([key, field]) => [key, values[key] ?? String(field.value)]),
    );
    update(
      await api<Session>(`/sessions/${session.id}/invoice/verify`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ actor: "Dock Supervisor", fields: edits }),
      }),
    );
    setValues({});
  }
  return (
    <div className="evidence-column">
      <section className="card">
        <div className="card-head">
          <span>
            <ScanLine size={18} /> INVOICE SCANNER
          </span>
          <span className="step-tag">VISION + OCR</span>
        </div>
        <div className="card-content">
          <div className="section-title">
            <h3>Invoice details</h3>
            <span className="muted">01 / Evidence</span>
          </div>
          <p className="muted">
            Scan the supplier invoice against the agreed purchase order.
          </p>
          <input
            ref={invoiceInput}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            capture="environment"
            hidden
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) run(() => upload("invoice", false, file));
            }}
          />
          {!invoice ? (
            <div
              className="upload-zone"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const file = e.dataTransfer.files[0];
                if (file && !busy) run(() => upload("invoice", false, file));
              }}
            >
              <div className="scan-icon">
                <ScanLine size={34} />
              </div>
              <strong>Drop an invoice. Uncover the difference.</strong>
              <span>PNG, JPG or WebP · up to 12 MB</span>
              <button
                className="button"
                disabled={busy}
                onClick={() => invoiceInput.current?.click()}
              >
                <Upload size={15} />
                Upload / snap invoice
              </button>
            </div>
          ) : (
            <>
              <div className="invoice-preview">
                <img
                  src={session.data.invoice_url}
                  alt="Uploaded supplier invoice"
                />
                <svg
                  viewBox="0 0 1000 1000"
                  preserveAspectRatio="none"
                  aria-label="Invoice OCR bounding boxes"
                >
                  {allFields.map(([key, field]) => {
                    const [y, x, y2, x2] = field.bbox;
                    return (
                      <rect
                        key={key}
                        x={x}
                        y={y}
                        width={x2 - x}
                        height={y2 - y}
                        className={`${field.confidence < 0.85 ? "low" : ""} ${active === key ? "active" : ""}`}
                        onClick={() => setActive(key)}
                      >
                        <title>
                          {key}: {field.value} (
                          {Math.round(field.confidence * 100)}%)
                        </title>
                      </rect>
                    );
                  })}
                </svg>
                <span className="document-label">
                  {invoice.invoice_number.value} · OCR OVERLAY
                </span>
              </div>
              <div className="ocr-fields">
                {allFields
                  .filter(
                    ([key, field]) =>
                      !key.startsWith("line_items") ||
                      field.confidence < 0.85 ||
                      active === key,
                  )
                  .map(([key, field]) => (
                    <label
                      key={key}
                      className={
                        field.confidence < 0.85 && !field.human_verified
                          ? "flagged"
                          : ""
                      }
                    >
                      <span>
                        {key.replaceAll("_", " ")}
                        <small>
                          {Math.round(field.confidence * 100)}%{" "}
                          {field.human_verified ? "· verified" : ""}
                        </small>
                      </span>
                      <input
                        aria-label={key}
                        type={key === "invoice_date" ? "date" : "text"}
                        disabled={locked}
                        value={values[key] ?? String(field.value)}
                        onFocus={() => setActive(key)}
                        onChange={(e) =>
                          setValues((v) => ({ ...v, [key]: e.target.value }))
                        }
                      />
                      {field.confidence < 0.85 && !field.human_verified && (
                        <AlertTriangle size={15} />
                      )}
                    </label>
                  ))}
              </div>
              <button
                disabled={
                  busy ||
                  locked ||
                  (!!session.data.invoice_verified &&
                    Object.keys(values).length === 0)
                }
                className={`button full ${session.data.invoice_verified ? "verified" : "amber-button"}`}
                onClick={() => run(verify)}
              >
                {session.data.invoice_verified ? (
                  <ShieldCheck size={16} />
                ) : (
                  <Check size={16} />
                )}{" "}
                {session.data.invoice_verified
                  ? Object.keys(values).length
                    ? "Save invoice corrections"
                    : "Invoice human verified"
                  : "Verify fields & accept invoice"}
              </button>
              {variances.map((variance) => (
                <div className="alert crimson" key={variance.sku}>
                  <AlertTriangle size={16} />
                  <div>
                    <strong>Rate variance detected</strong>
                    <span>
                      Invoice {inr(variance.invoice)} / carton · PO{" "}
                      {inr(variance.po)} / carton
                    </span>
                  </div>
                  <b>RATE ALERT</b>
                </div>
              ))}
            </>
          )}
          {samplesEnabled && (
            <button
              className="button sample full"
              disabled={busy || !!invoice}
              onClick={() => run(() => upload("invoice", true))}
            >
              <FileCheck2 size={16} />
              Load Sample Sharma Traders Invoice<span>DEMO</span>
            </button>
          )}
          {samplesEnabled && balanceSample && !invoice && (
            <button
              className="button sample full"
              disabled={busy}
              onClick={() =>
                run(() => upload("invoice", true, undefined, true))
              }
            >
              <FileCheck2 size={16} /> Load Sample Balance Invoice
              <span>DEMO</span>
            </button>
          )}
        </div>
      </section>
      <section className="card">
        <div className="card-head">
          <span>
            <Camera size={18} /> DAMAGE EVIDENCE
          </span>
          <span className="step-tag">SHA-256 VERIFIED</span>
        </div>
        <div className="card-content">
          <input
            ref={damageInput}
            type="file"
            accept="image/*"
            capture="environment"
            hidden
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) run(() => upload("damage-photo", false, file));
            }}
          />
          {invoice && (
            <label className="form-label">
              Damage photo SKU
              <select
                aria-label="Damage photo SKU"
                disabled={locked}
                value={
                  damageSku ||
                  session.data.proposal?.sku ||
                  String(invoice.line_items[0].sku.value)
                }
                onChange={(e) => setDamageSku(e.target.value)}
              >
                {invoice.line_items.map((line) => (
                  <option
                    key={String(line.sku.value)}
                    value={String(line.sku.value)}
                  >
                    {line.sku.value}
                  </option>
                ))}
              </select>
            </label>
          )}
          {session.data.evidence?.map((e) => (
            <div className="damage-item" key={e.sha256}>
              <img src={e.url} alt="Damage inspection evidence" />
              <div>
                <span className="tag amber">
                  {e.damage_type.replaceAll("_", " ")}
                </span>
                <span className="tag amber">
                  {e.disposition || e.severity} ·{" "}
                  {e.damaged_visible ?? e.visible_cartons_estimate} visible
                </span>
                <p>{e.visual_audit_summary}</p>
                <code title={e.sha256}>{e.sha256.slice(0, 22)}…</code>
                <small>{new Date(e.timestamp).toLocaleString("en-IN")}</small>
              </div>
            </div>
          ))}
          {!session.data.evidence?.length && (
            <div className="damage-empty">
              <Camera size={25} />
              <div>
                <strong>Proof that travels with the claim.</strong>
                <p className="muted">
                  Photograph damage before moving to quarantine.
                </p>
              </div>
            </div>
          )}
          <div className="button-row">
            <button
              className="button"
              disabled={busy || locked}
              onClick={() => damageInput.current?.click()}
            >
              <Upload size={15} />
              Add photo
            </button>
            {samplesEnabled && (
              <button
                className="button sample"
                disabled={busy || locked}
                onClick={() => run(() => upload("damage-photo", true))}
              >
                Load Sample Damage Photo
              </button>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
