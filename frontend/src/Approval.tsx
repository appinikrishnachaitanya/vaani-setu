import { useState } from "react";
import {
  CheckCheck,
  GitCompareArrows,
  ShieldCheck,
  Layers,
  ExternalLink,
  X,
  Copy,
  Send,
  FileJson,
  Printer,
  AlertTriangle,
} from "lucide-react";
import { api, json, inr } from "./api";
import { DriverSignature } from "./DriverSignature";
import { DamageFusion } from "./DamageFusion";
import type { Commit, Dispatch, MatchLine, Session } from "./types";

export function Approval({
  session,
  samplesEnabled,
  demo,
  busy,
  run,
  refresh,
}: {
  session: Session;
  samplesEnabled: boolean;
  demo: boolean;
  busy: boolean;
  run: (task: () => Promise<void>) => void;
  refresh: () => Promise<void>;
}) {
  const [selected, setSelected] = useState<MatchLine | null>(null),
    [retry, setRetry] = useState(""),
    [dispatch, setDispatch] = useState<Dispatch | null>(null),
    [dispatchTab, setDispatchTab] = useState(0),
    [shareLink, setShareLink] = useState<{
      url: string;
      expires_at: string;
    } | null>(null);
  const match = session.data.reconciliation;
  const claimId = session.data.commit?.claim_id;
  async function approve(concurrent: boolean) {
    const key =
      sessionStorage.getItem(`commit-${session.id}`) || crypto.randomUUID();
    sessionStorage.setItem(`commit-${session.id}`, key);
    const request = () =>
      api<Commit>(`/sessions/${session.id}/approve-and-commit`, {
        ...json({ approved_by: "Operations Manager" }),
        headers: {
          "Content-Type": "application/json",
          "X-Idempotency-Key": key,
        },
      });
    const results = await Promise.all(
      Array.from({ length: concurrent ? 3 : 1 }, request),
    );
    if (concurrent) {
      setRetry(
        `${new Set(results.map((r) => r.grn_id)).size} GRN · ${results.filter((r) => r.idempotent_replay).length} safe replays · zero double inventory`,
      );
    }
    await refresh();
  }
  if (!match)
    return (
      <div className="tab-empty">
        <GitCompareArrows size={48} />
        <h2>Invoice verification required</h2>
        <p>
          Extract the invoice, confirm every dock count, then return here for
          exact reconciliation.
        </p>
        <span className="tag">PO ↔ INVOICE ↔ DOCK</span>
      </div>
    );
  return (
    <div className="approval">
      <div className="studio-summary">
        <div>
          <span className="eyebrow">OPERATIONS MANAGER / APPROVAL STUDIO</span>
          <h2>Three-way match</h2>
          <p className="muted">
            Deterministic Decimal reconciliation. Every discrepancy linked to
            proof.
          </p>
        </div>
        <div className="claim-total">
          <span>
            {Number(match.total) > 0
              ? "PROPOSED COMMERCIAL CLAIM"
              : "CLAIM AMOUNT"}
          </span>
          <strong>{inr(match.total)}</strong>
          <small>
            {Number(match.total) > 0
              ? "Subject to vendor confirmation"
              : "No billable discrepancies"}
          </small>
        </div>
      </div>
      <section className="card matrix">
        <div className="card-head">
          <span>
            <GitCompareArrows size={18} /> THREE-WAY RECONCILIATION
          </span>
          <span className="tag green">DECIMAL ENGINE</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>SKU / PACK</th>
                <th>PO QTY · RATE</th>
                <th>INVOICE QTY · RATE</th>
                <th>DOCK A / D / S</th>
                <th>DISCREPANCIES</th>
                <th>CLAIM</th>
              </tr>
            </thead>
            <tbody>
              {match.lines.map((line) => (
                <tr
                  key={line.sku}
                  onClick={() => setSelected(line)}
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") setSelected(line);
                  }}
                >
                  <td>
                    <strong>{line.sku.replace("SKU-", "")}</strong>
                    <small>Verified carton conversion</small>
                  </td>
                  <td>
                    <code>{line.ordered} CTN</code>
                    <small>{inr(line.po_rate)}</small>
                  </td>
                  <td>
                    <code>{line.invoice_qty} CTN</code>
                    <small
                      className={
                        line.invoice_rate !== line.po_rate ? "red" : ""
                      }
                    >
                      {inr(line.invoice_rate)}
                    </small>
                  </td>
                  <td>
                    <code>
                      <span className="green">{line.accepted}</span> /{" "}
                      <span className="amber">{line.damaged}</span> /{" "}
                      <span className="red">{line.short}</span>
                    </code>
                  </td>
                  <td>
                    <div className="flag-list">
                      {line.flags.length ? (
                        line.flags.map((flag) => (
                          <span
                            className={`tag ${flag === "DAMAGED_GOODS" ? "amber" : "red"}`}
                            key={flag}
                          >
                            {flag.replaceAll("_", " ")}
                          </span>
                        ))
                      ) : (
                        <span className="tag green">MATCHED</span>
                      )}
                    </div>
                  </td>
                  <td>
                    <strong className={Number(line.claim) ? "red" : "green"}>
                      {inr(line.claim)}
                    </strong>
                    <small>
                      View evidence <ExternalLink size={11} />
                    </small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {selected && (
        <section className="card inspector">
          <div className="card-head">
            <span>EVIDENCE INSPECTOR / {selected.sku}</span>
            <button
              className="icon-button"
              aria-label="Close inspector"
              onClick={() => setSelected(null)}
            >
              <X size={17} />
            </button>
          </div>
          <div className="proof-grid">
            <div>
              <span className="eyebrow">INVOICE PROOF</span>
              <img
                className="proof-invoice"
                src={session.data.invoice_url}
                alt="Invoice supporting discrepancy"
              />
              <p>
                PO {inr(selected.po_rate)} · Invoice{" "}
                <b className="red">{inr(selected.invoice_rate)}</b>
              </p>
            </div>
            <div>
              <span className="eyebrow">SUPERVISOR CONFIRMATION</span>
              {session.data.conversation?.map((c, i) => (
                <p key={i} className="proof-quote">
                  {c.text}
                </p>
              ))}
              <p className="green">
                Confirmed: {selected.accepted} accepted / {selected.damaged}{" "}
                damaged / {selected.short} short
              </p>
              <button
                className="button"
                onClick={() => {
                  const u = new SpeechSynthesisUtterance(
                    session.data.conversation
                      ?.filter((c) => c.role === "user")
                      .map((c) => c.text)
                      .join(". ") || "No transcript",
                  );
                  u.lang = "hi-IN";
                  speechSynthesis.speak(u);
                }}
              >
                Read transcript aloud
              </button>
            </div>
            <div>
              <span className="eyebrow">DAMAGE CHAIN OF CUSTODY</span>
              {session.data.evidence?.map((e) => (
                <div key={e.sha256}>
                  <img src={e.url} alt="Timestamped damage evidence" />
                  <span className="tag amber">{e.damage_type}</span>
                  <p>{e.timestamp}</p>
                  <code className="hash">{e.sha256}</code>
                </div>
              ))}
            </div>
          </div>
        </section>
      )}
      <div className="claim-math">
        {match.lines
          .filter((line) => Number(line.claim) > 0)
          .map((line) => (
            <div key={line.sku}>
              <span>
                Short delivery <b>{inr(line.components.SHORT_DELIVERY)}</b>
              </span>
              <i>+</i>
              <span>
                Quarantined damage <b>{inr(line.components.DAMAGED_GOODS)}</b>
              </span>
              <i>+</i>
              <span>
                Rate overcharge <b>{inr(line.components.PRICE_MISMATCH)}</b>
              </span>
              <i>=</i>
              <strong>{inr(line.claim)}</strong>
            </div>
          ))}
      </div>
      {!session.data.commit && (
        <>
          <DamageFusion
            session={session}
            busy={busy}
            run={run}
            refresh={refresh}
          />
          <DriverSignature
            session={session}
            demo={demo}
            busy={busy}
            run={run}
            refresh={refresh}
          />
        </>
      )}
      <div className="execution-bar">
        <div>
          <ShieldCheck size={21} />
          <span>
            <strong>
              {session.data.commit
                ? "Receipt committed exactly once"
                : "Ready for controlled execution"}
            </strong>
            <small>
              {session.data.commit?.grn_id ||
                "Sellable and quarantine inventory are updated atomically."}
            </small>
          </span>
        </div>
        <div className="button-row">
          {samplesEnabled && (
            <button
              className="button"
              disabled={busy || !session.data.driver_attestation}
              onClick={() => run(() => approve(true))}
            >
              <Layers size={16} />
              Test 3× concurrent retry
            </button>
          )}
          <button
            className="button primary"
            disabled={
              busy ||
              !!session.data.commit ||
              match.blocking_pack_mismatch ||
              !session.data.driver_attestation ||
              !!session.data.damage_check?.requires_clarification
            }
            onClick={() => run(() => approve(false))}
          >
            <CheckCheck size={17} />
            {Number(match.total) > 0
              ? "Approve GRN & Create Claim"
              : "Approve GRN"}
          </button>
        </div>
      </div>
      {retry && (
        <div className="alert green">
          <ShieldCheck size={18} />
          {retry}
        </div>
      )}
      {claimId && (
        <button
          className="button primary"
          disabled={busy}
          onClick={() =>
            run(async () =>
              setDispatch(await api<Dispatch>(`/claims/${claimId}/dispatch`)),
            )
          }
        >
          <Send size={16} />
          Vendor Claim & Accountant Handoff
        </button>
      )}
      {session.data.commit && (
        <section className="card export-panel">
          <div className="card-head">
            <span>ACCOUNTANT HANDOFF</span>
            <span className="tag">MANUAL ERP IMPORT</span>
          </div>
          <div className="card-content">
            <h3>Download posted receipt</h3>
            <p className="muted">
              {claimId
                ? "Excel contains a GRN summary and flat import sheet. The PDF contains the commercial claim and its evidence."
                : "This delivery has no billable discrepancies. Excel contains the GRN and flat import sheet."}
            </p>
            <div className="button-row">
              <a
                className="button primary"
                href={`/api/receipts/${session.id}/export/xlsx`}
              >
                Download GRN Excel
              </a>
              {claimId && (
                <a
                  className="button"
                  href={`/api/claims/${claimId}/export/pdf`}
                >
                  Download PDF Claim Packet
                </a>
              )}
            </div>
            <small className="muted">
              The accountant reviews and imports these files in the accounting
              ERP. No automatic posting is performed.
            </small>
          </div>
        </section>
      )}
      {claimId && (
        <section className="card share-panel">
          <div className="card-head">
            <span>VENDOR ACCEPTANCE LINK</span>
            <span className="tag">7 DAYS · ONE RESPONSE</span>
          </div>
          <div className="card-content">
            <p className="muted">
              Share only this claim with the vendor. A fresh link revokes all
              previous links. Acceptance does not mark settlement.
            </p>
            <button
              className="button primary"
              disabled={busy}
              onClick={() =>
                run(async () => {
                  const result = await api<{ url: string; expires_at: string }>(
                    `/claims/${claimId}/acceptance-link`,
                    json({}),
                  );
                  setShareLink({
                    ...result,
                    url: new URL(result.url, location.origin).href,
                  });
                })
              }
            >
              Create vendor review link
            </button>
            {shareLink && (
              <div className="share-result">
                <input
                  aria-label="Vendor acceptance link"
                  readOnly
                  value={shareLink.url}
                />
                <button
                  className="button"
                  onClick={() =>
                    run(async () =>
                      navigator.clipboard.writeText(shareLink.url),
                    )
                  }
                >
                  <Copy size={14} />
                  Copy link
                </button>
                <a
                  className="button"
                  href={shareLink.url}
                  target="_blank"
                  rel="noreferrer"
                >
                  Preview vendor portal
                </a>
                <small>
                  Expires{" "}
                  {new Date(shareLink.expires_at).toLocaleString("en-IN")}.
                  Anyone holding the link can view and respond to this claim.
                </small>
              </div>
            )}
          </div>
        </section>
      )}
      <p className="statutory">
        <AlertTriangle size={14} />
        Proposed Commercial Discrepancy Claim — Subject to Vendor Confirmation.
        Statutory GST Debit/Credit Note adjustments remain in accounting ERP.
      </p>
      {dispatch && (
        <div className="modal-backdrop">
          <section
            className="dispatch-modal card"
            role="dialog"
            aria-modal="true"
            aria-label="Vendor dispatch"
          >
            <div className="card-head">
              <span>VENDOR DISPATCH / {session.data.commit?.claim_id}</span>
              <button
                className="icon-button"
                aria-label="Close dispatch"
                onClick={() => setDispatch(null)}
              >
                <X />
              </button>
            </div>
            <div className="modal-tabs">
              {[
                "Vendor message",
                "Excel / PDF handoff",
                "Commercial claim packet",
              ].map((tab, i) => (
                <button
                  className={dispatchTab === i ? "active" : ""}
                  key={tab}
                  onClick={() => setDispatchTab(i)}
                >
                  {i === 0 ? (
                    <Send size={15} />
                  ) : i === 1 ? (
                    <FileJson size={15} />
                  ) : (
                    <Printer size={15} />
                  )}{" "}
                  {tab}
                </button>
              ))}
            </div>
            <div className="modal-content">
              {dispatchTab === 0 ? (
                <>
                  <pre className="message-preview">{dispatch.message}</pre>
                  <button
                    className="button primary"
                    onClick={() =>
                      run(async () => {
                        await navigator.clipboard.writeText(dispatch.message);
                        await api(
                          `/claims/${session.data.commit!.claim_id}/status`,
                          json(
                            {
                              actor: "Operations Manager",
                              status: "SENT_TO_VENDOR",
                            },
                            "PATCH",
                          ),
                        );
                        await refresh();
                        setDispatch(null);
                      })
                    }
                  >
                    <Copy size={15} />
                    Copy message & mark sent
                  </button>
                  <p className="muted">
                    Copies a draft for you to send. Vendor delivery and ERP
                    posting are tracked manually.
                  </p>
                </>
              ) : dispatchTab === 1 ? (
                <div className="accountant-downloads">
                  <h3>Accounting import files</h3>
                  <p className="muted">
                    The Excel workbook includes a readable GRN summary and a
                    flat per-SKU import sheet. The PDF contains the commercial
                    claim, evidence hashes, damage photos and driver
                    acknowledgment.
                  </p>
                  <div className="button-row">
                    <a
                      className="button primary"
                      href={`/api/claims/${session.data.commit!.claim_id}/export/xlsx`}
                    >
                      Download GRN Excel
                    </a>
                    <a
                      className="button"
                      href={`/api/claims/${session.data.commit!.claim_id}/export/pdf`}
                    >
                      Download PDF Claim Packet
                    </a>
                  </div>
                  <p className="muted">
                    Accountant reviews the mapping and imports into the ERP
                    manually. No statutory GST note is posted by VaaniSetu.
                  </p>
                </div>
              ) : (
                <>
                  <iframe
                    title="Printable commercial claim packet"
                    srcDoc={dispatch.printable_html}
                  />
                  <a
                    className="button primary"
                    href={`/api/claims/${session.data.commit?.claim_id}/packet`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <Printer size={16} />
                    Open printable packet
                  </a>
                </>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
