# VaaniSetu deployment handoff

Deploy the dock app to private Cloud Run with Vertex AI and register the receipt-review agent with Gemini Enterprise. The deployed dock processes uploaded invoices, photos and microphone audio for imported purchase orders. The Enterprise agent reads the workspace's receipt facts. The operator interface handles approvals and inventory writes.

## Google Cloud prerequisites

- Enable billing and the Cloud Run, Cloud Build, Artifact Registry, Cloud SQL Admin, Secret Manager, Vertex AI, Cloud Storage and Discovery Engine APIs. `gcloud run deploy --source .` uses the root Dockerfile, Cloud Build and the regional Artifact Registry repository `cloud-run-source-deploy`. Grant `roles/run.builder` to the build service account. Confirm you have a Gemini Enterprise app you can administer with quota for agent registration. [Cloud Run source builds](https://docs.cloud.google.com/run/docs/deploying-source-code)
- Provision a fresh Cloud SQL for PostgreSQL database for the receiving workspace. The command below uses a Cloud SQL instance with a public IP and the Cloud Run managed connector. Give the Cloud Run service account `roles/cloudsql.client`. For a private-IP instance, configure VPC egress and the matching database connection first. PostgreSQL stores receipts, evidence and signatures. [Connect Cloud Run to Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/connect-run)
- Create separate Cloud Run and Agent Runtime service accounts. Grant both `roles/aiplatform.user` and grant the deployer permission to act as both. Vertex AI uses these service identities. The Agent Runtime deploy command needs a private Cloud Storage staging bucket that the deployer can write to and the Agent Runtime service agent can read from. Cloud Run also uses managed source staging during a source build. The app's evidence storage is PostgreSQL. [Agent Runtime deployment](https://docs.cloud.google.com/gemini-enterprise-agent-platform/scale/runtime/deploy-an-agent) · [Cloud Run source staging](https://docs.cloud.google.com/run/docs/reference/rest/v2/projects.locations.sourceUploads/upload)
- In Secret Manager, create `vaanisetu-db-url` and `vaanisetu-operations-key` and grant the Cloud Run service account access to them. Store the full SQLAlchemy URL in the database secret. For Cloud SQL sockets, use `postgresql+psycopg://USER:URL_ENCODED_PASSWORD@/DATABASE?host=/cloudsql/PROJECT:REGION:INSTANCE`. Use a long random operations key. [Cloud Run secrets](https://docs.cloud.google.com/run/docs/configuring/services/secrets)

## 1. Deploy private Cloud Run

Run from the folder containing the root `Dockerfile`. Replace the placeholder values. The example uses version `1` of each secret. Substitute the intended version if you have rotated one.

```powershell
gcloud auth login
$project = 'YOUR_PROJECT_ID'
$region = 'us-central1'
$sqlInstance = 'YOUR_PROJECT_ID:us-central1:YOUR_SQL_INSTANCE'
$runAccount = "vaanisetu-run@$project.iam.gserviceaccount.com"
$agentAccount = "vaanisetu-agent@$project.iam.gserviceaccount.com"
$stagingBucket = 'gs://YOUR_AGENT_STAGING_BUCKET'

gcloud run deploy vaanisetu --source . --project $project --region $region `
  --no-allow-unauthenticated --service-account $runAccount --max-instances 1 --timeout 900 `
  --set-cloudsql-instances $sqlInstance `
  --set-secrets 'DATABASE_URL=vaanisetu-db-url:1,OPERATIONS_ACCESS_KEY=vaanisetu-operations-key:1' `
  --set-env-vars "ENABLE_SAMPLE_DATA=false,GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=$project,GOOGLE_CLOUD_LOCATION=global,GOOGLE_CLOUD_LIVE_LOCATION=us-central1,GEMINI_AGENT_MODEL=gemini-3.5-flash-lite,GEMINI_LIVE_MODEL=gemini-3.8-live,ENTERPRISE_AGENT_SERVICE_ACCOUNT=$agentAccount"

$dockUrl = gcloud run services describe vaanisetu --project $project --region $region --format 'value(status.url)'
gcloud run services update vaanisetu --project $project --region $region `
  --update-env-vars "ENTERPRISE_AGENT_AUDIENCE=$dockUrl"
gcloud run services add-iam-policy-binding vaanisetu --project $project --region $region `
  --member "serviceAccount:$agentAccount" --role 'roles/run.invoker'
```

Grant your signed-in test account Cloud Run Invoker on this service if it needs access. In another terminal, open the authenticated local proxy with `gcloud run services proxy vaanisetu --project YOUR_PROJECT_ID --region us-central1 --port 8080`. Visit `http://localhost:8080` and enter the operations key. Keep the proxy running through the browser rehearsal. [Test a private service](https://docs.cloud.google.com/run/docs/triggering/https-request)

In Dock Operations, upload a JSON file through **Import suppliers, SKUs and purchase orders**. The top-level arrays are `suppliers`, `skus` and `purchase_orders`. Each supplier needs `id`, `name` and `gstin`. Each SKU needs `id`, `name` and carton `pack_size`. Each PO needs `id`, `vendor_id` and `lines`. Each line needs `sku`, ordered `quantity` in whole cartons and `unit_rate` in INR. Later imports may refer to saved supplier and SKU IDs. An identical import can be repeated safely. A changed definition for an existing ID is rejected so posted inventory and PO balances stay intact. Import the purchase orders before starting a receipt.

The deployment uses the Global Vertex endpoint for Gemini 3.5 Flash-Lite extraction and text calls, and `us-central1` for Gemini 3.8 Live audio. Use records approved for the chosen processing locations. [Gemini 3.5 Flash-Lite](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-5-flash-lite) · [Gemini 3.8 Live](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-live)

## 2. Deploy and register the agent

Use the same project, runtime region, agent service account, staging bucket and canonical Cloud Run URL above. From the repo root, run the following in your activated Python virtual environment.

```powershell
gcloud auth application-default login
python -m pip install -r enterprise_agent/requirements.txt
python -m enterprise_agent.deploy --project $project --region $region `
  --staging-bucket $stagingBucket --runtime-service-account $agentAccount --dock-url $dockUrl
```

Use the printed `projects/.../locations/.../reasoningEngines/...` resource to add **VaaniSetu Receipt Review** to your Gemini Enterprise app under **Agents → Add agent → Custom agent via Agent Runtime**. Publish it to the intended test users. The agent calls Cloud Run using a Google-signed ID token with the canonical service URL as its audience. It needs neither the dock operations key nor database credentials. [Register an ADK agent](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent) · [Service-to-service authentication](https://docs.cloud.google.com/run/docs/authenticating/service-to-service)

## 3. Verify the live workflow before recording

1. Import an authorized real PO, upload its invoice and any relevant evidence, and verify the printed invoice date and supplier GSTIN. Speak the actual counts through **Start live microphone**. Correct a count if the workflow calls for it, and check that the audit trail and breakdown show the right SKU. If you are recording a production event, have the operators perform the real confirmation and approval.
2. Open the registered Gemini Enterprise agent and ask which receipt needs action. Check that its reported gate and dock link match the workspace. Verify the link with an account that has Cloud Run access.
3. Record the live voice turn, the review decision and the Enterprise lookup in that order. Use values from the receipt and keep private supplier or driver details out of the recording.

## Local regression checks

The checks below use `ENABLE_SAMPLE_DATA=true` in the local regression environment. The Cloud Run instructions use real records and `ENABLE_SAMPLE_DATA=false`.

On a fresh sample, propose all three SKUs and stage the counts. Say “Ruko, 4 nahi, 2 damaged hain. Ye 1-litre oil ka count hai.” The 1L line moves to **46 accepted / 2 quarantined / 2 short**. The correction panel should show **₹13,300 → ₹9,700**. Confirming the old staged counts should fail. Review the new breakdown, restage it for voice confirmation, and explain the photo mismatch for the revised damaged count before the driver signs. Once signed, the receipt cannot be corrected by voice.

Ask Gemini Enterprise “Aaj kaunsa receipt atka hai, aur kiski action chahiye?” Verify it invokes `list_receiving_exceptions` without a receipt reference. The expected next owner progresses from the dock supervisor to the driver to the operations manager. The link should open that exact receipt. After commit, the receipt leaves this queue. The queue includes unresolved sample receipts from prior shifts.

## Measure the correction workflow

Run `.venv\Scripts\python.exe -m benchmarks.receiving_correction --trials 5` from the repo root. It compares manual dock-count edits with Hinglish transcript replay in an isolated database, checks all three SKU counts and the exact claim on every run, and reports local API time separately from count-field edits.

For a judge-facing task-time measurement, start each paired run at the same staged three-SKU breakdown. Give the operator the same correction while timing from when they hear it to when the revised claim is open at approval. Alternate manual entry and live voice first across runs. Record elapsed seconds, count-field edits and any retries. Check the three SKU counts and ₹9,700 total before counting a run as correct. Report the number of observed runs and median per path.

## Two-truck rehearsal

1. Commit the standard sample for **PO-2026-8860** with 44 accepted, four quarantined and two short on 1L oil. The first GRN opens a **₹13,300** claim. **Resolution & Audit → Backorders** should show two 1L cartons due. Ask the registered Enterprise agent “Kaunsa maal abhi aana baaki hai?” to verify `list_pending_backorders` returns the same balance and a link to Dock Operations.
2. Open **Receive the balance** and load the original invoice to verify the duplicate warning. It should name the original PO and GRN. Open another **Receive the balance** session and load **Sample Balance Invoice** (`INV-ST-9061`). Verify the invoice, say “Baaki dono cartons aa gaye,” confirm the one remaining SKU, and obtain the driver signature. Approve the GRN. The PO leaves the backorder queue, the original claim remains, and the second GRN is available as Excel.
3. In the claim register, mark the first claim sent or record the vendor’s response. Record `CN-DEMO-01` for **₹5,000** and verify **₹8,300 outstanding** in Dock Operations and the Enterprise exception queue. Record `CN-DEMO-02` for **₹8,300** and verify the claim settles. These entries record references to accounting documents already issued, with one credit-note reference per supplier.
