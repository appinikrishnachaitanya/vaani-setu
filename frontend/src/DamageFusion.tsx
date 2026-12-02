import { useState } from "react";
import { Eye, MessageCircleWarning, CheckCheck } from "lucide-react";
import { api, json } from "./api";
import type { Session } from "./types";
export function DamageFusion({
  session,
  busy,
  run,
  refresh,
}: {
  session: Session;
  busy: boolean;
  run: (task: () => Promise<void>) => void;
  refresh: () => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const check = session.data.damage_check;
  if (!check?.lines.length) return null;
  return (
    <section className="card fusion-card">
      <div className="card-head">
        <span>
          <Eye size={18} />
          MULTIMODAL DAMAGE CHECK
        </span>
        <span
          className={`tag ${check.requires_clarification ? "amber" : "green"}`}
        >
          {check.matches_voice
            ? "MATCHED"
            : check.requires_clarification
              ? "CLARIFICATION GATE"
              : "HUMAN EXPLAINED"}
        </span>
      </div>
      <div className="card-content">
        {check.lines.map((row) => (
          <div className="fusion-row" key={row.sku}>
            <code>{row.sku.replace("SKU-", "")}</code>
            <div>
              <span>
                Voice claim <b>{row.claimed_damaged}</b>
              </span>
              <span>
                Visible damage <b>{row.damaged_visible}</b>
              </span>
              <span className={row.matches_voice ? "green" : "amber"}>
                {row.matches_voice ? (
                  <CheckCheck size={18} />
                ) : (
                  <MessageCircleWarning size={18} />
                )}
              </span>
            </div>
          </div>
        ))}
        {check.requires_clarification ? (
          <>
            <p className="muted">
              The image does not substantiate the full spoken count. Is this a
              partial view, or should the count change?
            </p>
            <label className="form-label">
              Supervisor clarification
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Explain what the photo shows and how the full damaged count was checked."
              />
            </label>
            <button
              className="button amber-button full"
              disabled={busy || note.trim().length < 15}
              onClick={() =>
                run(async () => {
                  await api(
                    `/sessions/${session.id}/damage-clarification`,
                    json({ actor: "Dock Supervisor", explanation: note }),
                  );
                  await refresh();
                  setNote("");
                })
              }
            >
              Record clarification & resolve gate
            </button>
          </>
        ) : check.clarification ? (
          <div className="clarified">
            <CheckCheck size={17} />
            <p>
              {check.clarification.explanation}
              <small>
                {check.clarification.actor} · recorded in the audit trail
              </small>
            </p>
          </div>
        ) : (
          <p className="muted">
            Visible count agrees with the spoken claim. This remains a model
            observation, not a certification.
          </p>
        )}
      </div>
    </section>
  );
}
