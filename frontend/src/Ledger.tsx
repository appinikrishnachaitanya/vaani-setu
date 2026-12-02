import { useState } from "react";
import {
  IndianRupee,
  PackageX,
  Handshake,
  ShieldCheck,
  Search,
  Link2,
  ClipboardList,
} from "lucide-react";
import { api, json, inr } from "./api";
import type { Metrics } from "./types";
export function Ledger({
  metrics,
  run,
  refresh,
  receiveBalance,
}: {
  metrics: Metrics | null;
  run: (task: () => Promise<void>) => void;
  refresh: () => Promise<void>;
  receiveBalance: (poId: string) => Promise<void>;
}) {
  const [filter, setFilter] = useState("");
  const [credit, setCredit] = useState<{
    claimId: string;
    reference: string;
    amount: string;
    actor: string;
  } | null>(null);
  if (!metrics) return <p className="muted">Loading ledger…</p>;
  return (
    <div className="ledger">
      <div className="studio-summary">
        <div>
          <span className="eyebrow">RESOLUTION / CHAIN OF CUSTODY</span>
          <h2>Ledger overview</h2>
          <p className="muted">
            Discrepancy amounts, quarantined cartons, and posted receipts.
          </p>
        </div>
        <span className="tag green">
          <ShieldCheck size={14} />
          APPEND-ONLY AUDIT
        </span>
      </div>
      <div className="kpi-grid">
        {[
          {
            label: "Total discrepancy value",
            value: inr(metrics.total_discrepancy_value),
            icon: IndianRupee,
            color: "green",
          },
          {
            label: "Quarantined cartons",
            value: Number(metrics.quarantined_units).toString(),
            icon: PackageX,
            color: "amber",
          },
          {
            label: "Open vendor claims",
            value: metrics.open_claims,
            icon: Handshake,
            color: "red",
          },
          {
            label: "Receipts posted",
            value: metrics.idempotent_commits,
            icon: ShieldCheck,
            color: "green",
          },
        ].map((k) => (
          <div className="card kpi" key={k.label}>
            <span>
              {k.label}
              <k.icon size={18} className={k.color} />
            </span>
            <strong>{k.value}</strong>
            <small>Computed from receiving ledger</small>
          </div>
        ))}
      </div>
      <section className="card">
        <div className="card-head">
          <span>
            <Handshake size={18} /> VENDOR CLAIM REGISTER
          </span>
          <span className="muted">{metrics.claims.length} claims</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>COMMERCIAL CLAIM</th>
                <th>GRN</th>
                <th>VALUE</th>
                <th>VENDOR STATUS</th>
                <th>CREDIT NOTES</th>
              </tr>
            </thead>
            <tbody>
              {metrics.claims.map((c) => (
                <tr key={c.id}>
                  <td>
                    <code>{c.id}</code>
                  </td>
                  <td>
                    <code>{c.grn_id}</code>
                  </td>
                  <td className="green">{inr(c.total)}</td>
                  <td>
                    <select
                      aria-label={`Status for ${c.id}`}
                      value={c.status}
                      disabled={c.status === "CREDIT_NOTE_SETTLED"}
                      onChange={(e) => {
                        const value = e.target.value;
                        run(async () => {
                          await api(
                            `/claims/${c.id}/status`,
                            json(
                              { status: value, actor: "Operations Manager" },
                              "PATCH",
                            ),
                          );
                          await refresh();
                        });
                      }}
                    >
                      <option value={c.status}>
                        {c.status.replaceAll("_", " ")}
                      </option>
                      {(c.status === "DRAFT"
                        ? ["SENT_TO_VENDOR"]
                        : c.status === "VENDOR_DISPUTED"
                          ? ["SENT_TO_VENDOR"]
                          : c.status === "SENT_TO_VENDOR" ||
                              c.status === "ACCEPTED_BY_VENDOR"
                            ? ["VENDOR_DISPUTED"]
                            : []
                      ).map((status) => (
                        <option value={status} key={status}>
                          {status.replaceAll("_", " ")}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <strong>{inr(c.remaining_amount)} outstanding</strong>
                    {c.credit_notes.map((note) => (
                      <div key={note.reference} className="muted">
                        {note.reference} · {inr(note.amount)}
                      </div>
                    ))}
                    {c.status !== "DRAFT" &&
                      c.status !== "CREDIT_NOTE_SETTLED" && (
                        <button
                          type="button"
                          className="button ghost"
                          onClick={() =>
                            setCredit({
                              claimId: c.id,
                              reference: "",
                              amount: "",
                              actor: "",
                            })
                          }
                        >
                          Record credit note
                        </button>
                      )}
                  </td>
                </tr>
              ))}
              {!metrics.claims.length && (
                <tr>
                  <td colSpan={5} className="table-empty">
                    Approved commercial claims appear here.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {credit && (
          <form
            className="card-content credit-note-form"
            onSubmit={(event) => {
              event.preventDefault();
              run(async () => {
                await api(
                  `/claims/${credit.claimId}/credit-notes`,
                  json({
                    reference: credit.reference,
                    amount: credit.amount,
                    actor: credit.actor,
                  }),
                );
                setCredit(null);
                await refresh();
              });
            }}
          >
            <strong>Record credit note for {credit.claimId}</strong>
            <label>
              Credit-note reference{" "}
              <input
                value={credit.reference}
                maxLength={100}
                required
                onChange={(e) =>
                  setCredit({ ...credit, reference: e.target.value })
                }
              />
            </label>
            <label>
              Amount (INR){" "}
              <input
                type="number"
                min="0.01"
                step="0.01"
                value={credit.amount}
                required
                onChange={(e) =>
                  setCredit({ ...credit, amount: e.target.value })
                }
              />
            </label>
            <label>
              Accountant name{" "}
              <input
                value={credit.actor}
                maxLength={100}
                required
                onChange={(e) =>
                  setCredit({ ...credit, actor: e.target.value })
                }
              />
            </label>
            <div className="button-row">
              <button className="button primary" type="submit">
                Save credit note
              </button>
              <button
                className="button ghost"
                type="button"
                onClick={() => setCredit(null)}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </section>
      <div className="handover">
        <ClipboardList size={21} />
        <div>
          <strong>BACKORDERS</strong>
          {!metrics.backorders.length && <p>No backorders pending.</p>}
          {metrics.backorders.map((order) => (
            <div key={order.po_id}>
              <p>
                <strong>{order.po_id}</strong> · {order.vendor}
              </p>
              <p>
                {order.lines
                  .map((line) => `${line.sku}: ${line.remaining} cartons`)
                  .join(" · ")}
              </p>
              <button
                className="button"
                type="button"
                onClick={() => run(() => receiveBalance(order.po_id))}
              >
                Receive the balance
              </button>
            </div>
          ))}
        </div>
      </div>
      <section className="card">
        <div className="card-head">
          <span>
            <Link2 size={18} /> IMMUTABLE AUDIT LEDGER
          </span>
          <div className="search-box">
            <Search size={15} />
            <input
              placeholder="Filter actor or event…"
              aria-label="Filter audit trail"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
        </div>
        <div className="audit-list">
          {metrics.audit
            .filter((a) =>
              `${a.actor} ${a.action} ${a.hash}`
                .toLowerCase()
                .includes(filter.toLowerCase()),
            )
            .map((a) => (
              <details key={a.id}>
                <summary>
                  <span className="audit-node" />
                  <time>
                    {new Date(a.created_at).toLocaleTimeString("en-IN")}
                  </time>
                  <strong>{a.action.replaceAll("_", " ")}</strong>
                  <span>{a.actor}</span>
                  <code>{a.hash.slice(0, 16)}…</code>
                </summary>
                <pre>
                  {JSON.stringify(
                    {
                      before: a.before_json,
                      after: a.after_json,
                      hash: a.hash,
                      previous_hash: a.previous_hash,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
            ))}
          {!metrics.audit.length && (
            <p className="muted card-content">No audit events recorded yet.</p>
          )}
        </div>
      </section>
    </div>
  );
}
