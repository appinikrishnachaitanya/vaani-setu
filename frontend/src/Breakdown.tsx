import { useEffect, useState } from "react";
import { Check, SlidersHorizontal, ShieldCheck } from "lucide-react";
import { api, inr, json } from "./api";
import type { Count, PO, Session } from "./types";

export function Breakdown({
  session,
  po,
  busy,
  run,
  update,
}: {
  session: Session;
  po: PO | undefined;
  busy: boolean;
  run: (task: () => Promise<void>) => void;
  update: (s: Session) => void;
}) {
  const [counts, setCounts] = useState<Count[]>([]),
    [editing, setEditing] = useState(false);
  useEffect(() => {
    setCounts(
      session.data.counts ||
        session.data.pending_voice_counts ||
        po?.lines.map((line) => {
          const proposal =
            session.data.proposals?.[line.sku] ||
            (session.data.proposal?.sku === line.sku
              ? session.data.proposal
              : undefined);
          return {
            sku: line.sku,
            accepted:
              proposal?.sku === line.sku ? String(proposal.accepted) : "",
            damaged: proposal?.sku === line.sku ? String(proposal.damaged) : "",
            short: proposal?.sku === line.sku ? String(proposal.short) : "",
          };
        }) ||
        [],
    );
  }, [
    session.id,
    session.data.proposal?.accepted,
    session.data.proposal?.damaged,
    session.data.proposal?.short,
    JSON.stringify(session.data.proposals),
    po?.id,
  ]);
  const proposal = session.data.proposal;
  if (!proposal)
    return (
      <section className="card waiting-card">
        <ShieldCheck size={24} />
        <div>
          <h3>Carton counts pending</h3>
          <p className="muted">
            Your voice creates a proposal. Nothing reaches inventory until you
            verify it.
          </p>
        </div>
      </section>
    );
  const confirmed = !!session.data.counts;
  const correction = session.data.voice_correction;
  const countRequest = {
    actor: "Dock Supervisor",
    counts,
    count_revision: session.data.count_revision ?? 0,
  };
  return (
    <section className="card breakdown">
      <div className="card-head">
        <span>
          <ShieldCheck size={18} /> DOCK COUNT CONFIRMATION
        </span>
        <span className={`tag ${confirmed ? "green" : "amber"}`}>
          {confirmed ? "CONFIRMED" : "HUMAN GATE"}
        </span>
      </div>
      <div className="card-content">
        <h3>Review carton counts</h3>
        <p className="muted">
          Received includes damaged stock. Confirm each SKU below.
        </p>
        {correction && (
          <div role="status" className="correction-summary">
            <strong>Spoken correction · {correction.sku}</strong>
            <p>Accepted / quarantined / short</p>
            <p>
              {correction.before.accepted} / {correction.before.damaged} /{" "}
              {correction.before.short}
              {" → "}
              {correction.after.accepted} / {correction.after.damaged} /{" "}
              {correction.after.short}
            </p>
            {correction.before_claim && correction.after_claim && (
              <p>
                Claim at correction {inr(correction.before_claim)} →{" "}
                {inr(correction.after_claim)}
              </p>
            )}
          </div>
        )}
        <p className="eyebrow" style={{ marginTop: 16 }}>
          LATEST PROPOSAL / {proposal.sku.replace("SKU-", "")}
        </p>
        <div className="equation">
          <span className="green">
            <b>{proposal.accepted}</b>Accepted
          </span>
          <i>+</i>
          <span className="amber">
            <b>{proposal.damaged}</b>Quarantine
          </span>
          <i>+</i>
          <span className="red">
            <b>{proposal.short}</b>Missing
          </span>
          <i>=</i>
          <span>
            <b>{proposal.ordered}</b>Ordered
          </span>
        </div>
        <div className="quantity-bar">
          <i style={{ flex: proposal.accepted, background: "var(--green)" }} />
          <i style={{ flex: proposal.damaged, background: "var(--amber)" }} />
          <i style={{ flex: proposal.short, background: "var(--red)" }} />
        </div>
        {proposal.ambiguous && (
          <div className="alert amber">
            Ambiguous phrasing: review whether the damaged cartons are included
            in received.
          </div>
        )}
        <div className="counts-grid">
          <span>SKU / CARTONS</span>
          <span>ACCEPT</span>
          <span>DAMAGE</span>
          <span>SHORT</span>
          {counts.map((row, index) => (
            <div className="count-row" key={row.sku}>
              <code>{row.sku.replace("SKU-", "")}</code>
              {(["accepted", "damaged", "short"] as const).map((key) => (
                <input
                  key={key}
                  aria-label={`${row.sku} ${key}`}
                  type="number"
                  min="0"
                  step="1"
                  placeholder="Confirm"
                  disabled={
                    confirmed ||
                    (!editing && !!session.data.proposals?.[row.sku])
                  }
                  value={row[key]}
                  onChange={(e) =>
                    setCounts((old) =>
                      old.map((r, i) =>
                        i === index ? { ...r, [key]: e.target.value } : r,
                      ),
                    )
                  }
                />
              ))}
            </div>
          ))}
        </div>
        <div className="button-row">
          <button
            className="button primary"
            disabled={
              busy ||
              confirmed ||
              !counts.length ||
              !session.data.invoice_verified ||
              counts.some((row) =>
                [row.accepted, row.damaged, row.short].some((v) => v === ""),
              )
            }
            onClick={() =>
              run(async () => {
                update(
                  await api<Session>(
                    `/sessions/${session.id}/confirm-breakdown`,
                    json(countRequest),
                  ),
                );
              })
            }
          >
            <Check size={16} />
            {confirmed ? "Breakdown confirmed" : "Haan, Confirm Breakdown"}
          </button>
          <button
            className="button ghost"
            disabled={confirmed}
            onClick={() => setEditing((v) => !v)}
          >
            <SlidersHorizontal size={15} />
            Adjust counts
          </button>
        </div>
        {!session.data.invoice_verified && (
          <small className="amber">
            Verify the invoice fields first to unlock confirmation.
          </small>
        )}
        <button
          className="button full"
          disabled={
            busy ||
            confirmed ||
            !counts.length ||
            !session.data.invoice_verified ||
            counts.some((row) =>
              [row.accepted, row.damaged, row.short].some((v) => v === ""),
            )
          }
          onClick={() =>
            run(async () => {
              update(
                await api<Session>(
                  `/sessions/${session.id}/stage-voice-confirmation`,
                  json(countRequest),
                ),
              );
            })
          }
        >
          Stage counts for “Haan, confirm karo”
        </button>
        {session.data.pending_voice_counts && (
          <small className="green">
            Voice gate ready. Say or type “Haan, confirm karo” to lock these
            exact counts.
          </small>
        )}
      </div>
    </section>
  );
}
