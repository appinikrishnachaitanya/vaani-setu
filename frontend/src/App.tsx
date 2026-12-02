import { useCallback, useEffect, useRef, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  AudioLines,
  Warehouse,
  GitCompareArrows,
  ScrollText,
  Terminal,
  ChevronRight,
  ClipboardList,
  FileText,
  PackageCheck,
  Truck,
  Upload,
  Plus,
  Command,
  Activity,
  CheckCircle2,
  AlertCircle,
  X,
  LoaderCircle,
  ArrowUpRight,
} from "lucide-react";
import { api, json } from "./api";
import type { Metrics, PO, Session } from "./types";
import { Evidence } from "./Evidence";
import { VoiceConsole } from "./VoiceConsole";
import { Breakdown } from "./Breakdown";
import { Approval } from "./Approval";
import { Ledger } from "./Ledger";
import { DriverSignature } from "./DriverSignature";
import { DamageFusion } from "./DamageFusion";
import { Mission } from "./Mission";

const views = [
  {
    title: "Dock receiving",
    nav: "Receiving",
    description:
      "Manage incoming deliveries, verify invoices, and confirm carton counts.",
    icon: Warehouse,
  },
  {
    title: "Match & approval",
    nav: "Match & approval",
    description:
      "Compare the purchase order, invoice, and physical receipt before approval.",
    icon: GitCompareArrows,
  },
  {
    title: "Claims & audit",
    nav: "Claims & audit",
    description: "Track vendor claims, backorders, and receiving activity.",
    icon: ScrollText,
  },
];

const receiptStates: Record<string, string> = {
  OPEN: "Open",
  PENDING_MANAGER_APPROVAL: "Awaiting approval",
  COMMITTED_GRN: "Receipt posted",
  COMMITTED_GRN_AND_CLAIM: "Receipt and claim posted",
};

export default function App() {
  const [session, setSession] = useState<Session | null>(null),
    [sessions, setSessions] = useState<Session[]>([]),
    [pos, setPos] = useState<PO[]>([]),
    [selectedPo, setSelectedPo] = useState(""),
    [metrics, setMetrics] = useState<Metrics | null>(null),
    [demo, setDemo] = useState(true),
    [samplesEnabled, setSamplesEnabled] = useState<boolean | undefined>(),
    [tab, setTab] = useState(0),
    [trace, setTrace] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const importInput = useRef<HTMLInputElement>(null);
  const purchaseOrderInput = useRef<HTMLSelectElement>(null);
  const refresh = useCallback(async () => {
    const [m, list, p] = await Promise.all([
      api<Metrics>("/dashboard/metrics"),
      api<Session[]>("/sessions"),
      api<{ purchase_orders: PO[] }>("/pos"),
    ]);
    setMetrics(m);
    setSessions(list);
    setPos(p.purchase_orders);
    setSelectedPo((current) =>
      p.purchase_orders.some((po) => po.id === current)
        ? current
        : (p.purchase_orders[0]?.id ?? ""),
    );
    if (session) {
      setSession(await api<Session>(`/sessions/${session.id}`));
    }
  }, [session?.id]);
  const run = useCallback((task: () => Promise<void>) => {
    setBusy(true);
    setError("");
    void task()
      .catch((e: unknown) =>
        setError(e instanceof Error ? e.message : "Unexpected error"),
      )
      .finally(() => setBusy(false));
  }, []);
  useEffect(() => {
    run(async () => {
      const [cfg, p, list, m] = await Promise.all([
        api<{ demo: boolean; samples_enabled: boolean }>("/config"),
        api<{ purchase_orders: PO[] }>("/pos"),
        api<Session[]>("/sessions"),
        api<Metrics>("/dashboard/metrics"),
      ]);
      setDemo(cfg.demo);
      setSamplesEnabled(cfg.samples_enabled);
      setPos(p.purchase_orders);
      setSelectedPo((current) =>
        p.purchase_orders.some((po) => po.id === current)
          ? current
          : (p.purchase_orders[0]?.id ?? ""),
      );
      setSessions(list);
      setMetrics(m);
      const params = new URLSearchParams(window.location.search);
      const requestedId = params.get("session");
      const showLedger = params.get("view") === "ledger";
      if (showLedger) setTab(2);
      if (requestedId) {
        try {
          const requested = await api<Session>(
            `/sessions/${encodeURIComponent(requestedId)}`,
          );
          setSession(requested);
          if (!showLedger && requested.state === "PENDING_MANAGER_APPROVAL")
            setTab(1);
        } catch (cause) {
          setSession(list[0] ?? null);
          throw cause;
        }
      } else if (list.length) setSession(list[0]);
      else if (cfg.samples_enabled && p.purchase_orders.length) {
        const s = await api<Session>(
          "/sessions",
          json({ po_id: p.purchase_orders[0].id }),
        );
        setSession(s);
        setSessions([s]);
      }
    });
  }, [run]);
  useEffect(() => {
    if (!session) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    let ws: WebSocket;
    const connect = () => {
      ws = new WebSocket(
        `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/live/${session.id}`,
      );
      ws.onopen = () => ws.send(JSON.stringify({ type: "subscribe" }));
      ws.onmessage = (event) => {
        const msg = JSON.parse(event.data as string) as { type: string };
        if (msg.type === "trace" || msg.type === "state_changed")
          void refresh().catch(() => {});
      };
      ws.onclose = () => {
        if (!disposed) timer = setTimeout(connect, 2500);
      };
    };
    connect();
    return () => {
      disposed = true;
      clearTimeout(timer);
      ws?.close();
    };
  }, [session?.id, refresh]);
  const po = pos.find((p) => p.id === session?.po_id);
  const activePo = po
    ? { ...po, lines: po.lines.filter((line) => Number(line.remaining) > 0) }
    : undefined;
  async function newSession(poId = selectedPo) {
    const s = await api<Session>("/sessions", json({ po_id: poId }));
    setSelectedPo(poId);
    setSession(s);
    setSessions((old) => [s, ...old]);
    setTab(0);
  }
  async function importOrders(file: File) {
    if (file.size > 4 * 1024 * 1024)
      throw new Error("Choose a receiving JSON file under 4 MB");
    let data: unknown;
    try {
      data = JSON.parse(await file.text());
    } catch {
      throw new Error("Choose a valid receiving JSON file");
    }
    const result = await api<{ purchase_order_ids: string[] }>(
      "/receiving-data/import",
      json(data),
    );
    if (result.purchase_order_ids.length)
      setSelectedPo(result.purchase_order_ids[0]);
    await refresh();
  }
  const view = views[tab];
  const ready = samplesEnabled !== undefined;
  const aiStatus = !ready
    ? "Connecting"
    : !demo
      ? "Gemini configured"
      : samplesEnabled
        ? "Local replay"
        : "Gemini offline";
  const openOrders = pos.filter((order) =>
    order.lines.some((line) => Number(line.remaining) > 0),
  );
  const usablePo = openOrders.some((order) => order.id === selectedPo)
    ? selectedPo
    : (openOrders[0]?.id ?? "");
  const awaitingApproval = sessions.filter(
    (receipt) => receipt.state === "PENDING_MANAGER_APPROVAL",
  ).length;
  const receiptStatus =
    session &&
    (receiptStates[session.state] ??
      session.state.toLowerCase().replaceAll("_", " "));

  return (
    <div className="app receiving-app">
      <div className="rail">
        <a className="brand" href="/" aria-label="VaaniSetu home">
          <span className="brand-icon">
            <AudioLines size={22} />
          </span>
          <span>
            VaaniSetu<small>Workspace</small>
          </span>
        </a>
        <div className="rail-label">Operations</div>
        <nav aria-label="Operations">
          {views.map((item, index) => (
            <button
              key={item.title}
              aria-current={tab === index ? "page" : undefined}
              onClick={() => setTab(index)}
            >
              <item.icon size={18} />
              <span>{item.nav}</span>
              {index === 1 && awaitingApproval > 0 && (
                <span className="nav-count">{awaitingApproval}</span>
              )}
            </button>
          ))}
        </nav>
      </div>
      <div className="workspace-frame">
        <header className="workspace-topbar">
          <div className="breadcrumb">
            <span>Operations</span>
            <ChevronRight size={13} />
            <strong>{view.title}</strong>
          </div>
          <div className="workspace-actions">
            <span
              className={`workspace-status ${ready && !demo ? "online" : ""}`}
            >
              <i />
              {aiStatus}
            </span>
            <button
              className={`button activity-button ${trace ? "selected" : ""}`}
              aria-expanded={trace}
              aria-controls="agent-activity"
              onClick={() => setTrace((value) => !value)}
            >
              <Activity size={16} /> Activity
            </button>
          </div>
        </header>
        <div className="shell">
          <main id="workspace-content">
            {samplesEnabled === false && (
              <input
                hidden
                ref={importInput}
                aria-label="Import receiving JSON"
                type="file"
                accept=".json,application/json"
                disabled={busy}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (file) run(() => importOrders(file));
                }}
              />
            )}
            <div className="page-heading">
              <div>
                <h1>{view.title}</h1>
                <p>{view.description}</p>
              </div>
              {tab === 0 && samplesEnabled === false && (
                <button
                  className="button"
                  disabled={busy}
                  onClick={() => importInput.current?.click()}
                >
                  <Upload size={16} />
                  Import receiving data
                </button>
              )}
            </div>
            {tab !== 2 && demo && ready && (
              <div className="workspace-notice" role="status">
                <AlertCircle size={16} />
                <span>
                  {samplesEnabled
                    ? "Local replay is active."
                    : "Invoice extraction and live voice require Gemini credentials."}
                </span>
              </div>
            )}
            {tab === 0 && (
              <div
                className="operations-summary"
                aria-label="Receiving overview"
              >
                {[
                  {
                    label: "Open purchase orders",
                    value: openOrders.length,
                    icon: ClipboardList,
                  },
                  {
                    label: "Deliveries in progress",
                    value: sessions.filter(
                      (receipt) => !receipt.state.startsWith("COMMITTED_"),
                    ).length,
                    icon: Truck,
                  },
                  {
                    label: "Awaiting approval",
                    value: awaitingApproval,
                    icon: GitCompareArrows,
                  },
                ].map(({ label, value, icon: Icon }) => (
                  <div className="summary-tile" key={label}>
                    <span className="summary-icon">
                      <Icon size={19} />
                    </span>
                    <div>
                      <span>{label}</span>
                      <strong>{ready ? value : "—"}</strong>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {tab !== 2 && (sessions.length > 0 || openOrders.length > 0) && (
              <section
                className="delivery-controls"
                aria-label="Delivery controls"
              >
                {sessions.length > 0 && (
                  <div className="current-delivery">
                    <label>
                      Current delivery
                      <select
                        aria-label="Select receiving session"
                        value={session?.id ?? ""}
                        onChange={(event) => {
                          const id = event.target.value;
                          run(async () =>
                            setSession(
                              await api<Session>(
                                `/sessions/${encodeURIComponent(id)}`,
                              ),
                            ),
                          );
                        }}
                      >
                        {!session && (
                          <option value="" disabled>
                            Select a delivery
                          </option>
                        )}
                        {sessions.map((receipt) => (
                          <option key={receipt.id} value={receipt.id}>
                            {receipt.po_id} · {receipt.id.slice(0, 8)}
                          </option>
                        ))}
                      </select>
                    </label>
                    {receiptStatus && (
                      <span className="tag">{receiptStatus}</span>
                    )}
                  </div>
                )}
                {tab === 0 && openOrders.length > 0 && (
                  <div className="new-delivery">
                    <label>
                      Purchase order
                      <select
                        ref={purchaseOrderInput}
                        aria-label="PO for new delivery"
                        value={usablePo}
                        onChange={(event) => setSelectedPo(event.target.value)}
                      >
                        {openOrders.map((order) => (
                          <option key={order.id} value={order.id}>
                            {order.id} · {order.vendor.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      className="button primary"
                      disabled={busy || !usablePo}
                      onClick={() => run(() => newSession(usablePo))}
                    >
                      <Plus size={16} />
                      New delivery
                    </button>
                  </div>
                )}
              </section>
            )}
            {error && (
              <div className="alert error" role="alert">
                <AlertCircle size={18} />
                <span>{error}</span>
                <button
                  className="icon-button"
                  aria-label="Dismiss error"
                  onClick={() => setError("")}
                >
                  <X size={15} />
                </button>
              </div>
            )}
            {busy && (
              <div className="loading-line">
                <LoaderCircle size={14} className="spin" />
                Updating workspace…
              </div>
            )}
            <AnimatePresence mode="wait">
              <motion.div
                key={`${tab}-${session?.id}`}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.18 }}
              >
                {tab === 2 ? (
                  <Ledger
                    metrics={metrics}
                    run={run}
                    refresh={refresh}
                    receiveBalance={newSession}
                  />
                ) : session ? (
                  tab === 0 ? (
                    <>
                      <div className="context-strip">
                        <span>
                          <Warehouse size={16} />{" "}
                          {activePo?.vendor.name || session.po_id}
                        </span>
                        <code>{session.po_id}</code>
                        <span>
                          {activePo?.lines.length ??
                            session.data.invoice?.line_items.length ??
                            0}{" "}
                          line items
                        </span>
                      </div>
                      <div className="workbench">
                        <Evidence
                          samplesEnabled={samplesEnabled === true}
                          session={session}
                          po={activePo}
                          busy={busy}
                          run={run}
                          update={setSession}
                        />
                        <div className="voice-column">
                          <VoiceConsole
                            samplesEnabled={samplesEnabled === true}
                            session={session}
                            demo={demo}
                            busy={busy}
                            run={run}
                            refresh={refresh}
                          />
                          <Breakdown
                            key={session.data.count_revision ?? 0}
                            session={session}
                            po={activePo}
                            busy={busy}
                            run={run}
                            update={setSession}
                          />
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
                        </div>
                      </div>
                      {session.data.reconciliation && (
                        <button className="next-step" onClick={() => setTab(1)}>
                          <span>
                            <CheckCircle2 size={19} />
                            Dock verified. Your 3-way match is ready.
                          </span>
                          <strong>
                            Review & approve <ArrowUpRight size={16} />
                          </strong>
                        </button>
                      )}
                    </>
                  ) : (
                    <Approval
                      samplesEnabled={samplesEnabled === true}
                      demo={demo}
                      session={session}
                      busy={busy}
                      run={run}
                      refresh={refresh}
                    />
                  )
                ) : (
                  <section className="receiving-empty">
                    <div className="empty-content">
                      <span className="empty-icon">
                        <PackageCheck size={23} />
                      </span>
                      <h2>
                        {!ready
                          ? error
                            ? "Workspace unavailable"
                            : "Loading workspace"
                          : tab === 1
                            ? "No delivery selected"
                            : openOrders.length
                              ? "Start a delivery"
                              : "Import your first purchase order"}
                      </h2>
                      <p>
                        {!ready
                          ? error
                            ? "Reconnect to the warehouse to load receiving records."
                            : "Retrieving purchase orders and delivery records."
                          : tab === 1
                            ? "Choose a delivery from Receiving to review its match."
                            : openOrders.length
                              ? "Choose an open purchase order to start recording this delivery."
                              : "Upload a receiving JSON file with suppliers, SKUs, and purchase orders to start receiving."}
                      </p>
                      {ready && tab === 1 && (
                        <button
                          className="button primary"
                          onClick={() => setTab(0)}
                        >
                          <Warehouse size={16} />
                          Go to Receiving
                        </button>
                      )}
                      {ready && tab === 0 && openOrders.length > 0 && (
                        <button
                          className="button"
                          onClick={() => purchaseOrderInput.current?.focus()}
                        >
                          Choose purchase order
                          <ChevronRight size={15} />
                        </button>
                      )}
                      {ready &&
                        tab === 0 &&
                        openOrders.length === 0 &&
                        samplesEnabled === false && (
                          <button
                            className="button primary"
                            disabled={busy}
                            onClick={() => importInput.current?.click()}
                          >
                            <Upload size={16} />
                            Import receiving data
                          </button>
                        )}
                    </div>
                    <div className="empty-art" aria-hidden="true">
                      <span className="art-document">
                        <FileText size={48} strokeWidth={1.25} />
                      </span>
                      <span className="art-box">
                        <PackageCheck size={48} strokeWidth={1.3} />
                      </span>
                    </div>
                  </section>
                )}
              </motion.div>
            </AnimatePresence>
          </main>
          {trace && (
            <aside
              className="trace-drawer"
              id="agent-activity"
              aria-label="Agent activity"
            >
              <div className="trace-heading">
                <div>
                  <Terminal size={18} />
                  <strong>Agent activity</strong>
                  <button
                    className="icon-button"
                    style={{ marginLeft: "auto" }}
                    aria-label="Close agent activity"
                    onClick={() => setTrace(false)}
                  >
                    <X size={16} />
                  </button>
                </div>
              </div>
              <p className="trace-intro">
                Tool calls and approval events for the selected delivery.
              </p>
              <div className="trace-status">
                <span className="pulse-dot" />
                {demo
                  ? samplesEnabled
                    ? "Deterministic tool replay"
                    : "Gemini credentials missing"
                  : "Gemini configured"}
                <span>{session?.traces.length || 0} events</span>
              </div>
              <Mission session={session} />
              <div className="trace-timeline">
                {session?.traces.length ? (
                  session.traces.map((t) => (
                    <motion.div
                      initial={{ opacity: 0, x: 8 }}
                      animate={{ opacity: 1, x: 0 }}
                      className={`trace-item ${t.kind === "ERROR" ? "trace-error" : t.kind.includes("HITL") ? "trace-gate" : ""}`}
                      key={t.id}
                    >
                      <span className="trace-node">
                        {t.kind.includes("HITL") ? (
                          <Command size={12} />
                        ) : t.kind === "VISION" ? (
                          <ScanIcon />
                        ) : (
                          <Activity size={12} />
                        )}
                      </span>
                      <div className="trace-meta">
                        <label>{t.kind}</label>
                        <time>
                          {new Date(t.created_at).toLocaleTimeString("en-IN", {
                            hour12: false,
                          })}
                        </time>
                      </div>
                      <code>{t.tool}</code>
                      <pre>{JSON.stringify(t.detail, null, 2)}</pre>
                    </motion.div>
                  ))
                ) : (
                  <div className="trace-placeholder">
                    <Terminal size={30} />
                    <h4>No activity yet</h4>
                    <p>Events appear here when a delivery is processed.</p>
                  </div>
                )}
              </div>
              <div className="trace-foot">
                <span className="green">●</span>Persistent trace · every tool
                invocation logged
              </div>
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}
function ScanIcon() {
  return <span>◈</span>;
}
