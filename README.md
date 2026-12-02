# VaaniSetu

Voice-to-resolution for Indian warehouse deliveries. FastAPI + React + Gemini tool calling, with real receiving data by default. Import suppliers, SKUs, and purchase orders from Receiving.

For the hackathon cloud release, follow [Deployment handoff](DEPLOYMENT.md). It covers the private Cloud Run app, Gemini Enterprise registration, and the live judge rehearsal.

## P0 delivery assurance and manual accountant exports

To run the isolated sample walkthrough, set `ENABLE_SAMPLE_DATA=true` before starting the app with a separate database. The three-SKU fixture is **PO-2026-8860 / INV-ST-9060**. Existing POs and receipts are preserved. It includes 50 oil 1L cartons, 30 tea cartons, and 40 oil 500ml cartons. Select it for a new delivery, load the sample invoice and damage photo, and run the first Hinglish turn. The agent asks about the next unproposed SKU; say **Tea pura aaya** and **500ml oil pura aaya**, or use the explicitly labeled demo buttons. The live coordinator uses the same SKU-aware quantity tool; model-driven behavior still needs valid Gemini credentials.

Vision now returns visible damaged count, disposition and observation confidence. A deterministic comparison checks that observation against the spoken/confirmed count. It never adds together overlapping photos to inflate the visible count. The illustrated sample shows one carton against a claim of four, so it deliberately raises a clarification gate. Record why the photo is a partial view, or correct counts before supervisor confirmation. The explanation is audited and becomes part of the receipt hash. Low-confidence observations also require clarification.

After every SKU count is confirmed, hand the phone to the driver. The driver reviews received (accepted + quarantined), accepted, damaged and short cartons for every SKU, enters their name, consents, and draws a signature. With Gemini credentials they can instead record **Haan, confirm karo**; the original recording and verbatim transcription are retained. The server binds the attestation to a SHA-256 digest of the invoice, counts, evidence hashes and damage clarification. A stale digest or unresolved mismatch blocks signing. A missing/stale driver acknowledgment blocks the atomic commit. This is a recorded acknowledgment, not independently verified identity or guaranteed legal non-repudiation.

**Agent activity** projects the current plan from persisted facts: planning, tool use, clarification, human gate, execution and vendor resolution. Its exception count comes from the deterministic reconciliation. It shows the active policy gates and keeps the underlying tool trace available; it does not expose or fabricate private model reasoning.

After commitment, **Accountant Handoff** offers exactly two download formats:

- **Excel (.xlsx)**: a GRN Summary sheet and a flat GRN Import sheet. Quantities and INR amounts are typed numeric cells; IDs and SKUs are text. These are committed snapshot values, with no executable user-supplied formulas.
- **PDF claim packet**: GRN/claim references, PO/invoice/dock counts, exact discrepancy calculations, driver signature or declaration, supervisor clarification, timestamped damage photos and SHA-256 hashes. Every page carries the statutory disclaimer.

The accountant reviews the target accounting system's column mapping and imports manually. There is no automatic ERP posting or GST debit/credit note creation. Download endpoints are `/api/claims/{claim_id}/export/xlsx` and `/api/claims/{claim_id}/export/pdf`; exports are logged in the audit ledger. The underlying legacy voucher JSON API remains available for compatibility, but the handoff UI uses Excel and PDF.

**Create vendor review link** issues a seven-day bearer link. The token is kept in the URL fragment and sent to scoped endpoints via the Authorization header; only its hash is stored in the database. Issuing another link revokes previous links. The vendor sees this claim's GRN, line math, photos, evidence hashes and driver acknowledgment and submits one accept/dispute response. Duplicate identical submissions replay the recorded result. Acceptance changes the claim to `ACCEPTED_BY_VENDOR`, broadcasts a live update, and remains distinct from `CREDIT_NOTE_SETTLED`. A disputed claim can receive a new link after review. Links are created locally; the app does not send them to anyone or make localhost publicly reachable.

Before deploying the vendor portal publicly, set a long private **OPERATIONS_ACCESS_KEY**. The cloud Compose configuration requires it. Operator API routes, evidence paths, exports and WebSockets then require an eight-hour HttpOnly operator session; `/api/auth/status` and the sign-in screen support this gate. Vendor endpoints require their scoped bearer link instead. An unset key leaves local prototype operations open; shared-key access is not per-user enterprise RBAC. Production SSO, role enforcement and independently verified vendor/driver identity remain further hardening.

P1 remains roadmap only: expiry/batch workflows, vendor scoring, automated follow-up tasks, additional languages, and direct ERP/WhatsApp connectors. Existing open PO balances continue to preserve shortages; no new scheduled follow-up automation was created.

## Repository

```text
backend/
  agent/
    tools.py                 Seven tools, ADK definition, vision schemas and tracing
    vaanisetu_agent.py       Bounded autonomous Gemini function-call loop
    live.py                  Duplex Gemini Live PCM WebSocket bridge
  routes/api.py              Receiving, approval, dispatch and dashboard API
  tests/test_reconciliation_and_idempotency.py
  config.py                  Developer API / Vertex settings
  database.py                SQLAlchemy engine and sessions
  models.py                  POs, SKU inventory, sessions, claims, evidence and audit
  schemas.py                 Pydantic request and vision contracts
  services.py                Decimal reconciliation, state machine and atomic commit
  seed.py                    Indian master data and Pillow-generated PNG samples
  events.py                  WebSocket trace fanout
  main.py                    Application and optional frontend static serving
  requirements.txt
  Dockerfile
frontend/
  public/pcm-worklet.js       Microphone resampling and little-endian PCM16 encoding
  src/
    App.tsx                  Navigation, sessions and persistent judge trace
    Evidence.tsx             Invoice overlays and damage capture
    VoiceConsole.tsx         Live audio, barge-in and text/audio fallback
    Breakdown.tsx            Explicit per-SKU human confirmation
    Approval.tsx             Match matrix, retry proof and dispatch packet
    Ledger.tsx               KPIs, claim resolution and audit ledger
    api.ts, types.ts, styles.css, main.tsx
  Dockerfile
  nginx.conf.template        Same-origin API and WebSocket proxy
compose.yaml                 Local deployment, persistent SQLite volume
compose.cloudrun.yaml        Separate images in one Cloud Run service
Dockerfile                   Optional all-in-one Cloud Run image
.env.example
```

## Start with Docker Compose

Start Docker Desktop, then run from the repository root:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Open [VaaniSetu](http://localhost:8080). The frontend and backend have independent Dockerfiles. Nginx serves React and forwards `/api`, `/assets-evidence`, and `/ws` to the backend. The API stays on the internal network. SQLite is stored in the named `warehouse-data` volume. Uploaded image bytes are also persisted in the database, and their original SHA-256 is retained.

```powershell
docker compose down
```

This stops the app while retaining data. Do not use `down -v` unless you intend to erase the local volumes.

## Run without Docker

Requires Python 3.11+ and Node.js 20.19+ or 22+.

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r backend/requirements.txt
Copy-Item .env.example .env
.venv\Scripts\python -m uvicorn backend.main:app --reload --port 8000
```

In a second terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open the Vite URL printed in the terminal, normally [localhost:5173](http://localhost:5173). The Vite proxy keeps all API, image, and WebSocket traffic on the same origin. [OpenAPI documentation](http://localhost:8000/docs) is available on the backend.

## Judge demo

1. Create a delivery for **PO-2026-8860** (three SKUs). The original two-line PO-2026-8841 remains available for regression/demo compatibility.
2. Load the sample Sharma invoice. Verify the amber 71% lot number; model confidence remains unchanged after human verification.
3. Load the sample damage photo for **SKU-OIL-1L-CTN**. Its grade shows one visibly damaged, unsellable carton.
4. Simulate the first Hinglish turn. The agent proposes **44 accepted / 4 quarantined / 2 short**, asks about tea next, and flags the rate overcharge.
5. Say/type **Tea pura aaya**, then **500ml oil pura aaya**, or use the clearly labeled per-SKU demo buttons. Each creates a separate explicit proposal.
6. Explain the photo/count mismatch (the photo is only a partial view), or adjust the dock count before confirming. Click **Haan, Confirm Breakdown** after every SKU is explicit.
7. Hand the phone to the driver. Enter their name, review all SKU counts, draw a signature and check the acknowledgment consent. Live voice attestation is available when Gemini credentials are configured.
8. Open **3-Way Match & Approval**. The exact total is **INR 13,300.00**: `2 * 1800 + 4 * 1800 + 50 * 50`. Test the three concurrent retries: one GRN/claim, two safe replays. No inventory is updated twice.
9. Download **GRN Excel** and **PDF Claim Packet** for manual accountant import. Preview/copy the vendor dispute draft; no message is sent automatically.
10. Create a vendor review link. Open its claim-scoped portal, inspect the photos and driver acknowledgment, then accept or dispute. The operations dashboard updates live. Acceptance remains open until an accountant records credit-note settlement.

A committed delivery changes remaining PO quantities. Open **Resolution & Audit → Backorders → Receive the balance** for the next truck. The new receipt uses only outstanding SKU lines. A clean delivery produces a GRN with an Excel export and leaves any earlier claim open. Local Compose preserves receipts and balances. See the [two-truck rehearsal](DEPLOYMENT.md#two-truck-rehearsal).

## Gemini configuration

For the Developer API, set `GEMINI_API_KEY` in `.env` and restart the backend. For Vertex AI, set `GOOGLE_GENAI_USE_VERTEXAI=true`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, and `GOOGLE_CLOUD_LIVE_LOCATION` if the Live endpoint uses a different location. Use Application Default Credentials or the Cloud Run service identity. Import your POs from Receiving. Sample data is off by default.

The requested model defaults are preserved in `.env.example`. Model availability, region access, quotas, preview retirement and Live compatibility depend on your account. Choose an available model through `GEMINI_AGENT_MODEL` and `GEMINI_LIVE_MODEL` if a default is unavailable. The application returns provider errors and retains the trace; it does not silently label a deterministic response as live AI.

Live mode uses the official `google-genai` SDK, a bounded multi-step function-call loop, and the same seven typed tools registered in an ADK `LlmAgent`. The commit `FunctionTool` declares `require_confirmation=True`; the GenAI dispatcher independently refuses model-originated commit attempts. The HTTP approval endpoint supplies the explicit manager action. The app uses GenAI as its execution runtime; it does not claim to run an ADK Runner or ADK-managed durable sessions.

Browser microphone input is resampled to 16 kHz mono PCM16 by an AudioWorklet; returned 24 kHz PCM16 is scheduled for playback. An interruption event stops queued playback. Microphones require HTTPS or localhost and browser permission. A recorded-audio HTTP fallback and transcript fallback use the same coordinator. Browser speech synthesis is used for HTTP responses; it is a reading of the transcript, not replay of the supervisor's original recording. Live latency is network/model dependent and is not guaranteed below one second.

Without credentials, only the supplied sample assets receive deterministic extraction and damage analysis. Real uploads are refused with a clear instruction to configure Gemini. This prevents fabricated analysis of arbitrary customer documents.

## Cloud Run: separate containers are supported

Current Cloud Run supports a subset of Compose via `gcloud run compose up`. Each Compose service becomes a container inside **one** Cloud Run service, with the frontend designated as ingress. See [Google's Compose guide](https://docs.cloud.google.com/run/docs/deploy-run-compose). Two independently scaling Cloud Run services are another valid deployment topology; this repository's cloud Compose file uses one service with two containers.

Use a reachable PostgreSQL database for durable cloud data. Set a SQLAlchemy URL using the psycopg driver, for example `postgresql+psycopg://user:password@host:5432/vaanisetu`. Supply the actual URL securely in your environment. SQLite on Cloud Run's local filesystem is ephemeral and unsuitable for durable receipts. Uploaded image bytes live in PostgreSQL alongside their metadata; larger production evidence collections should move to object storage.

```powershell
# Configure your project, region, IAM and PostgreSQL access first.
# Set DATABASE_URL, GOOGLE_CLOUD_PROJECT and OPERATIONS_ACCESS_KEY first.
gcloud run compose up compose.cloudrun.yaml
```

Keep the deployed service private unless you deliberately configure public access. Use Secret Manager for production secrets rather than checked-in values. Cloud Run Compose is intended for development and supports only a subset of Compose options; local named SQLite volumes are deliberately absent from the cloud file. PostgreSQL connectivity, Cloud SQL attachment/VPC settings, service identity and region permissions must match your project.

Cloud Run WebSockets are supported but remain subject to the service request timeout, up to 60 minutes. Set an appropriate timeout on the deployed service. The trace subscription reconnects and reloads persisted snapshots. A paid Live audio session must be restarted after a disconnect. See [Google's WebSocket guidance](https://docs.cloud.google.com/run/docs/triggering/websockets).

The in-process event hub is intended for one backend worker and one instance. Durable state and idempotency are database-backed, but multi-instance real-time trace fanout needs a shared broker. Keep the default Cloud Run Compose single-instance configuration for the prototype. For production, provision PostgreSQL separately, migrate schema using a migration tool, use a broker for fanout, and apply infrastructure as code.

Optional single-image build:

```powershell
docker build -t vaanisetu .
docker run --rm -p 8080:8080 --env-file .env vaanisetu
```

That command uses an ephemeral container filesystem unless an external database is configured. Separate images plus Compose are the primary local path.

## API and integrity

The workflow enforces:

```text
INTAKE → INVOICE_EXTRACTED → VOICE_CLARIFICATION_NEEDED
→ SUPERVISOR_CONFIRMED → PENDING_MANAGER_APPROVAL
→ COMMITTED_GRN_AND_CLAIM → VENDOR_DISPATCHED → RESOLVED
```

A receipt with zero billable discrepancy ends at `COMMITTED_GRN`. Invoice verification and commit check the normalized supplier invoice reference against previously posted receipts. Credit-note settlement records one or more supplier references and exact amounts through `POST /api/claims/{claim_id}/credit-notes`. Partial credits keep the vendor status open. The claim settles only when the balance reaches zero.

Quantity and money calculations use Decimal; API quantities and amounts are serialized as decimal strings. Confidence is a floating-point probability, not a financial quantity. Integer whole-carton dock counts are validated against remaining PO quantities. Wrong SKU or pack discrepancies block commitment. The commercial claim allocates billed cartons to accepted stock first, then damaged stock, then undelivered cartons. The PO keeps its full physical backorder even when the invoice omits the missing cartons.

The commit transaction checks the session, invoice verification, confirmed counts, evidence requirements, and the current PO balance before creating the GRN/claim and changing inventory. SQLite uses `BEGIN IMMEDIATE`; PostgreSQL locks the receiving session and PO rows. An idempotency table has unique constraints on both key and session. Replays do not change inventory.

Every tool invocation and result is persisted and broadcast. Audit events contain actor, before/after JSON, UTC timestamp, previous hash and SHA-256 hash. ORM guards and database triggers reject audit row modification/deletion. Hash chaining is tamper-evident within the application, not a substitute for external WORM storage or privileged database access controls.

Actor labels remain explicit prototype roles rather than independently authenticated individual identities. The optional shared operations access key protects the operator workspace; per-user SSO/RBAC and tenant isolation remain production hardening work. Keep this prototype in a private environment. The claim disclaimer is embedded in messages, vouchers and printed packets:

> Proposed Commercial Discrepancy Claim — Subject to Vendor Confirmation. Statutory GST Debit/Credit Note adjustments remain in accounting ERP.

## Verify

```powershell
.venv\Scripts\python -m pytest backend/tests -q
cd frontend
npm run build
```

Tests use their own temporary database and never reset the development database. Coverage includes exact claim math, concurrent HTTP retries, state gates, immutable audit writes, pack blocking, rejection of model self-approval, staged voice confirmation, trace WebSocket connectivity, and cross-session key protection. Gemini network/audio behavior requires valid credentials and a microphone and is not covered by the deterministic test suite.
