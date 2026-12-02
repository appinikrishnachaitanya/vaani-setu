import { useCallback, useEffect, useState } from "react";
import {
  AudioLines,
  ShieldCheck,
  CheckCheck,
  MessageSquareWarning,
  Clock,
  FileCheck2,
} from "lucide-react";
import { inr } from "./api";
import type { MatchLine, DriverAttestation } from "./types";

type Review = {
  claim_id: string;
  grn_id: string;
  po_id: string;
  invoice_number: string;
  vendor_name: string;
  total: string;
  status: string;
  lines: MatchLine[];
  evidence: {
    sha256: string;
    timestamp: string;
    damage_type: string;
    severity: string;
    damaged_visible: number;
    visual_audit_summary: string;
    image_index: number;
  }[];
  driver: DriverAttestation | null;
  has_driver_artifact: boolean;
  driver_artifact_type: string;
  expires_at: string;
  receipt: {
    decision: string;
    respondent_name: string;
    note: string;
    timestamp: string;
  } | null;
  disclaimer: string;
  identity_notice: string;
};
function ScopedMedia({
  token,
  kind,
  index,
  audio = false,
}: {
  token: string;
  kind: string;
  index: number;
  audio?: boolean;
}) {
  const [url, setUrl] = useState(""),
    [error, setError] = useState(false);
  useEffect(() => {
    let current = "";
    let canceled = false;
    void fetch(`/api/vendor-claims/evidence/${kind}/${index}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(async (r) => {
        if (!r.ok) throw new Error("Evidence unavailable");
        return r.blob();
      })
      .then((blob) => {
        if (!canceled) {
          current = URL.createObjectURL(blob);
          setUrl(current);
        }
      })
      .catch(() => setError(true));
    return () => {
      canceled = true;
      if (current) URL.revokeObjectURL(current);
    };
  }, [token, kind, index]);
  if (error) return <p className="amber">Evidence unavailable.</p>;
  if (!url) return <p className="muted">Loading evidence…</p>;
  return audio ? (
    <audio controls src={url} />
  ) : (
    <img
      src={url}
      alt={kind === "driver" ? "Driver co-signature" : "Claim damage evidence"}
    />
  );
}
export function VendorPortal() {
  const [token] = useState(() => location.hash.slice(1)),
    [view, setView] = useState<Review | null>(null),
    [error, setError] = useState(""),
    [name, setName] = useState(""),
    [note, setNote] = useState(""),
    [consent, setConsent] = useState(false),
    [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    const r = await fetch("/api/vendor-claims/view", {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (!r.ok)
      throw new Error(
        r.status === 410
          ? "This link has expired. Request a fresh link from the warehouse."
          : "This claim link is unavailable or has been replaced.",
      );
    setView((await r.json()) as Review);
  }, [token]);
  useEffect(() => {
    void load().catch((e: unknown) =>
      setError(e instanceof Error ? e.message : "Unable to load claim"),
    );
  }, [load]);
  async function decide(decision: "ACCEPT" | "DISPUTE") {
    setBusy(true);
    setError("");
    try {
      const r = await fetch("/api/vendor-claims/decision", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          decision,
          respondent_name: name,
          note,
          consent,
        }),
      });
      const result = (await r.json()) as { detail?: string };
      if (!r.ok) throw new Error(result.detail || "Could not record response");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="vendor-portal">
      <header>
        <a className="brand" href="/">
          <span className="brand-icon">
            <AudioLines />
          </span>
          <span>
            Vaani<span className="green">Setu</span>
            <small>VENDOR RESOLUTION PORTAL</small>
          </span>
        </a>
        <span className="tag green">
          <ShieldCheck size={13} />
          CLAIM-SCOPED ACCESS
        </span>
      </header>
      <main>
        {!view ? (
          <section className="card portal-intro">
            <h2>
              {error
                ? "Claim link unavailable"
                : "Loading your commercial claim…"}
            </h2>
            <p className="muted">
              {error ||
                "Fetching the receipt, evidence and exact discrepancy amounts."}
            </p>
          </section>
        ) : (
          <>
            <section className="portal-intro">
              <span className="eyebrow">
                {view.vendor_name} / COMMERCIAL REVIEW
              </span>
              <h1>Claim details</h1>
              <p className="muted">
                Review the receipt and proposed discrepancies, then record your
                response.
              </p>
              <div className="portal-refs">
                <code>{view.claim_id}</code>
                <code>{view.grn_id}</code>
                <code>{view.po_id}</code>
                <span>Invoice {view.invoice_number}</span>
              </div>
            </section>
            <section className="card portal-total">
              <div>
                <FileCheck2 size={24} />
                <span>
                  PROPOSED COMMERCIAL CLAIM<strong>{inr(view.total)}</strong>
                </span>
              </div>
              <span
                className={`tag ${view.status === "VENDOR_DISPUTED" ? "amber" : "green"}`}
              >
                {view.status.replaceAll("_", " ")}
              </span>
            </section>
            <section className="card matrix">
              <div className="card-head">
                <span>RECEIPT & CLAIM BREAKDOWN</span>
                <span className="tag">INR · EXACT DECIMAL MATH</span>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>SKU</th>
                      <th>ACCEPTED / DAMAGE / SHORT</th>
                      <th>SHORT CLAIM</th>
                      <th>DAMAGE CLAIM</th>
                      <th>RATE CLAIM</th>
                      <th>TOTAL</th>
                    </tr>
                  </thead>
                  <tbody>
                    {view.lines.map((line) => (
                      <tr key={line.sku}>
                        <td>
                          <code>{line.sku}</code>
                        </td>
                        <td>
                          <code>
                            {line.accepted} / {line.damaged} / {line.short}
                          </code>
                        </td>
                        <td>{inr(line.components.SHORT_DELIVERY)}</td>
                        <td>{inr(line.components.DAMAGED_GOODS)}</td>
                        <td>{inr(line.components.PRICE_MISMATCH)}</td>
                        <td className="green">{inr(line.claim)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <div className="portal-evidence-grid">
              {view.evidence.map((e) => (
                <section className="card portal-evidence" key={e.image_index}>
                  <ScopedMedia
                    token={token}
                    kind="photo"
                    index={e.image_index}
                  />
                  <div className="card-content">
                    <span className="tag amber">
                      {e.damage_type} · {e.severity}
                    </span>
                    <p>{e.visual_audit_summary}</p>
                    <small>
                      {e.damaged_visible} visibly damaged ·{" "}
                      {new Date(e.timestamp).toLocaleString("en-IN")}
                    </small>
                    <code className="hash">SHA-256 {e.sha256}</code>
                  </div>
                </section>
              ))}
            </div>
            {view.driver && (
              <section className="card portal-driver">
                <div className="card-head">
                  <span>
                    <ShieldCheck size={17} />
                    DRIVER ACKNOWLEDGMENT
                  </span>
                  <span>{view.driver.driver_name}</span>
                </div>
                <div className="card-content">
                  {view.has_driver_artifact && (
                    <ScopedMedia
                      token={token}
                      kind="driver"
                      index={0}
                      audio={view.driver_artifact_type === "VOICE"}
                    />
                  )}
                  <p className="muted">
                    {view.driver.method} ·{" "}
                    {new Date(view.driver.timestamp).toLocaleString("en-IN")}
                  </p>
                  <code className="hash">
                    Receipt SHA-256 {view.driver.snapshot_hash}
                  </code>
                  <small className="muted">
                    Recorded acknowledgment; not independently authenticated
                    identity.
                  </small>
                </div>
              </section>
            )}
            {view.receipt ? (
              <section className="card vendor-receipt">
                <CheckCheck size={28} />
                <div>
                  <h2>
                    {view.receipt.decision === "ACCEPT"
                      ? "Claim acceptance recorded."
                      : "Your dispute is recorded."}
                  </h2>
                  <p>
                    {view.receipt.respondent_name} ·{" "}
                    {new Date(view.receipt.timestamp).toLocaleString("en-IN")}
                  </p>
                  <p className="muted">
                    {view.receipt.note || "No additional comment."}
                  </p>
                  <small>
                    Acceptance does not record credit-note settlement. The
                    operations team will complete the accounting process.
                  </small>
                </div>
              </section>
            ) : (
              <section className="card vendor-decision">
                <div className="card-head">
                  <span>YOUR RESPONSE</span>
                  <span className="tag amber">ONE RESPONSE PER LINK</span>
                </div>
                <div className="card-content">
                  <label className="form-label">
                    Your name
                    <input
                      value={name}
                      maxLength={100}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Vendor representative name"
                    />
                  </label>
                  <label className="form-label">
                    Comments / dispute explanation
                    <textarea
                      maxLength={2000}
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="For a dispute, explain the disagreement in at least 10 characters."
                    />
                  </label>
                  <label className="consent">
                    <input
                      type="checkbox"
                      checked={consent}
                      onChange={(e) => setConsent(e.target.checked)}
                    />
                    <span>
                      I am authorized to respond for this vendor and have
                      reviewed the displayed claim and evidence.
                    </span>
                  </label>
                  {error && (
                    <p className="alert red" role="alert">
                      {error}
                    </p>
                  )}
                  <div className="button-row">
                    <button
                      className="button primary"
                      disabled={busy || name.trim().length < 2 || !consent}
                      onClick={() => void decide("ACCEPT")}
                    >
                      <CheckCheck size={17} />
                      Accept Claim {inr(view.total)}
                    </button>
                    <button
                      className="button"
                      disabled={
                        busy ||
                        name.trim().length < 2 ||
                        !consent ||
                        note.trim().length < 10
                      }
                      onClick={() => void decide("DISPUTE")}
                    >
                      <MessageSquareWarning size={17} />
                      Dispute claim
                    </button>
                  </div>
                  <p className="muted">{view.identity_notice}</p>
                </div>
              </section>
            )}
            <div className="portal-footer">
              <p>{view.disclaimer}</p>
              <span>
                <Clock size={13} />
                Link valid until{" "}
                {new Date(view.expires_at).toLocaleString("en-IN")}
              </span>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
