import { Check, LockKeyhole, Target } from "lucide-react";
import type { Session } from "./types";
export function Mission({ session }: { session: Session | null }) {
  const mission = session?.data.mission;
  if (!session || !mission) return null;
  return (
    <section className="mission-plan">
      <div className="mission-objective">
        <Target size={17} />
        <span>MISSION</span>
        <h3>{mission.objective}</h3>
      </div>
      <div className="mission-status">
        <span className="tag amber">{mission.exceptions} exceptions</span>
        <span className="tag green">
          <LockKeyhole size={10} />
          POLICY ENFORCED
        </span>
      </div>
      <p>{mission.status}</p>
      <p>
        Session reference <code>{session.id}</code>
      </p>
      <ol>
        {mission.steps.map((step) => (
          <li className={step.done ? "done" : ""} key={step.name}>
            <span>{step.done ? <Check size={11} /> : <i />}</span>
            <div>
              <strong>{step.name}</strong>
              <small>{step.detail}</small>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
