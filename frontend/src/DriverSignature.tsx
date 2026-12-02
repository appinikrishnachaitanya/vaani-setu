import { useEffect, useRef, useState } from "react";
import { PenLine, ShieldCheck, Mic, RotateCcw } from "lucide-react";
import { api, json } from "./api";
import type { Session } from "./types";

export function DriverSignature({
  session,
  demo,
  busy,
  run,
  refresh,
}: {
  session: Session;
  demo: boolean;
  busy: boolean;
  run: (task: () => Promise<void>) => void;
  refresh: () => Promise<void>;
}) {
  const canvas = useRef<HTMLCanvasElement>(null),
    drawing = useRef(false),
    hasInk = useRef(false),
    recorder = useRef<MediaRecorder | null>(null),
    media = useRef<MediaStream | null>(null),
    chunks = useRef<Blob[]>([]);
  const [name, setName] = useState(""),
    [consent, setConsent] = useState(false),
    [recording, setRecording] = useState(false),
    [ink, setInk] = useState(false);
  const signed = session.data.driver_attestation;
  useEffect(
    () => () => {
      if (recorder.current) {
        recorder.current.onstop = null;
        if (recorder.current.state === "recording") recorder.current.stop();
      }
      media.current?.getTracks().forEach((track) => track.stop());
    },
    [],
  );
  function point(e: React.PointerEvent<HTMLCanvasElement>) {
    const rect = e.currentTarget.getBoundingClientRect();
    return [
      ((e.clientX - rect.left) * e.currentTarget.width) / rect.width,
      ((e.clientY - rect.top) * e.currentTarget.height) / rect.height,
    ] as const;
  }
  async function sign() {
    if (!canvas.current || !hasInk.current) return;
    await api(
      `/sessions/${session.id}/driver-attestation`,
      json({
        driver_name: name,
        snapshot_hash: session.data.receipt_hash,
        method: "SIGNATURE",
        signature_png: canvas.current.toDataURL("image/png"),
        consent,
      }),
    );
    await refresh();
  }
  async function record() {
    if (recording) {
      recorder.current?.stop();
      setRecording(false);
      return;
    }
    media.current = await navigator.mediaDevices.getUserMedia({ audio: true });
    const r = new MediaRecorder(media.current);
    recorder.current = r;
    chunks.current = [];
    r.ondataavailable = (e) => chunks.current.push(e.data);
    r.onstop = () => {
      media.current?.getTracks().forEach((t) => t.stop());
      const form = new FormData();
      form.append("driver_name", name);
      form.append("snapshot_hash", session.data.receipt_hash);
      form.append("consent", String(consent));
      form.append(
        "file",
        new Blob(chunks.current, { type: r.mimeType }),
        "driver.webm",
      );
      run(async () => {
        await api(`/sessions/${session.id}/driver-attestation/voice`, {
          method: "POST",
          body: form,
        });
        await refresh();
      });
    };
    r.start();
    setRecording(true);
  }
  if (!session.data.counts) return null;
  return (
    <section className="card driver-card">
      <div className="card-head">
        <span>
          <PenLine size={18} />
          DRIVER CO-SIGNATURE
        </span>
        <span className={`tag ${signed ? "green" : "amber"}`}>
          {signed ? "HASH-BOUND" : "REQUIRED BEFORE COMMIT"}
        </span>
      </div>
      <div className="card-content">
        {signed ? (
          <>
            <div className="driver-confirmed">
              <ShieldCheck size={25} />
              <div>
                <h3>Acknowledged by {signed.driver_name}</h3>
                <p className="muted">
                  {signed.method} ·{" "}
                  {new Date(signed.timestamp).toLocaleString("en-IN")}
                </p>
              </div>
            </div>
            {signed.artifact_url &&
              (signed.method === "SIGNATURE" ? (
                <img
                  className="signature-preview"
                  src={signed.artifact_url}
                  alt="Driver acknowledgment signature"
                />
              ) : (
                <audio controls src={signed.artifact_url} />
              ))}
            <code className="hash">Receipt SHA-256 {signed.snapshot_hash}</code>
            <small className="muted">
              Recorded acknowledgment; identity and legal enforceability are not
              independently verified.
            </small>
          </>
        ) : (
          <>
            <h3>Record driver acknowledgement</h3>
            <p className="muted">
              Review these exact carton counts before signing. Received includes
              quarantined stock.
            </p>
            <div className="driver-counts">
              {session.data.counts.map((row) => (
                <div key={row.sku}>
                  <code>{row.sku.replace("SKU-", "")}</code>
                  <span>
                    <b>{Number(row.accepted) + Number(row.damaged)}</b> received
                    · <b className="green">{row.accepted}</b> accepted ·{" "}
                    <b className="amber">{row.damaged}</b> damaged ·{" "}
                    <b className="red">{row.short}</b> short
                  </span>
                </div>
              ))}
            </div>
            {session.data.damage_check?.requires_clarification ? (
              <div className="alert amber">
                Resolve the photo/voice mismatch below before collecting the
                signature.
              </div>
            ) : (
              <>
                <label className="form-label">
                  Driver full name
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="As declared by the driver"
                  />
                </label>
                <canvas
                  ref={canvas}
                  width={720}
                  height={220}
                  aria-label="Draw driver signature"
                  className="signature-pad"
                  onPointerDown={(e) => {
                    e.currentTarget.setPointerCapture(e.pointerId);
                    const ctx = e.currentTarget.getContext("2d");
                    if (!ctx) return;
                    if (!hasInk.current) {
                      ctx.fillStyle = "#ffffff";
                      ctx.fillRect(0, 0, 720, 220);
                    }
                    const [x, y] = point(e);
                    ctx.beginPath();
                    ctx.moveTo(x, y);
                    ctx.strokeStyle = "#12252b";
                    ctx.lineWidth = 3;
                    ctx.lineCap = "round";
                    drawing.current = true;
                  }}
                  onPointerMove={(e) => {
                    if (!drawing.current) return;
                    const ctx = e.currentTarget.getContext("2d");
                    if (!ctx) return;
                    const [x, y] = point(e);
                    ctx.lineTo(x, y);
                    ctx.stroke();
                    hasInk.current = true;
                    setInk(true);
                  }}
                  onPointerUp={() => {
                    drawing.current = false;
                  }}
                  onPointerCancel={() => {
                    drawing.current = false;
                  }}
                />
                <button
                  className="button ghost small"
                  onClick={() => {
                    canvas.current?.getContext("2d")?.clearRect(0, 0, 720, 220);
                    hasInk.current = false;
                    setInk(false);
                  }}
                >
                  <RotateCcw size={13} />
                  Clear signature
                </button>
                <label className="consent">
                  <input
                    type="checkbox"
                    checked={consent}
                    onChange={(e) => setConsent(e.target.checked)}
                  />
                  <span>
                    I am the named driver and acknowledge the displayed receipt
                    counts and attached evidence.
                  </span>
                </label>
                <div className="button-row">
                  <button
                    className="button primary"
                    disabled={
                      busy || !ink || name.trim().length < 2 || !consent
                    }
                    onClick={() => run(sign)}
                  >
                    <PenLine size={15} />
                    Co-sign this receipt
                  </button>
                  <button
                    className="button"
                    disabled={
                      busy || demo || name.trim().length < 2 || !consent
                    }
                    onClick={() => run(record)}
                  >
                    <Mic size={15} />
                    {recording
                      ? "Stop & submit declaration"
                      : "Confirm by recorded voice"}
                  </button>
                </div>
                <small className="muted">
                  Voice: say “Haan, confirm karo”.{" "}
                  {demo
                    ? "Live recording needs Gemini; on-screen signatures work locally."
                    : "Recording and transcript are retained with the receipt hash."}
                </small>
              </>
            )}
          </>
        )}
      </div>
    </section>
  );
}
