export type Field = {
  value: string | number;
  confidence: number;
  bbox: number[];
  human_verified?: boolean;
};
export type Invoice = {
  invoice_number: Field;
  invoice_date?: Field;
  vendor_name: Field;
  gstin: Field;
  lot_number: Field;
  line_items: Record<string, Field>[];
};
export type Evidence = {
  url: string;
  sha256: string;
  timestamp: string;
  damage_type: string;
  severity: string;
  visual_audit_summary: string;
  visible_cartons_estimate: number;
  damaged_visible: number;
  disposition: string;
  observation_confidence: number;
  sku: string;
};
export type DriverAttestation = {
  driver_name: string;
  method: "SIGNATURE" | "VOICE";
  snapshot_hash: string;
  evidence_hash: string;
  artifact_url: string | null;
  declaration: string;
  timestamp: string;
  counts: Count[];
};
export type Proposal = {
  sku: string;
  accepted: number;
  damaged: number;
  short: number;
  ordered: number;
  ambiguous: boolean;
  alternative?: Record<string, number>;
};
export type Trace = {
  id: number;
  kind: string;
  tool: string;
  detail: Record<string, unknown>;
  created_at: string;
};
export type Audit = {
  id: number;
  session_id: string;
  action: string;
  actor: string;
  before_json: Record<string, unknown>;
  after_json: Record<string, unknown>;
  hash: string;
  previous_hash: string;
  created_at: string;
};
export type Count = {
  sku: string;
  accepted: string;
  damaged: string;
  short: string;
};
export type MatchLine = Count & {
  ordered: string;
  po_rate: string;
  invoice_qty: string;
  invoice_rate: string;
  backorder: string;
  flags: string[];
  claim: string;
  components: Record<string, string>;
};
export type Commit = {
  claim_id: string | null;
  grn_id: string;
  idempotent_replay: boolean;
};
export type Session = {
  id: string;
  po_id: string;
  state: string;
  traces: Trace[];
  audit: Audit[];
  data: {
    receipt_hash: string;
    driver_attestation?: DriverAttestation;
    damage_check?: {
      lines: {
        sku: string;
        claimed_damaged: number;
        damaged_visible: number;
        matches_voice: boolean;
      }[];
      matches_voice: boolean;
      requires_clarification: boolean;
      clarification?: { actor: string; explanation: string; timestamp: string };
    };
    proposals?: Record<string, Proposal>;
    mission?: {
      objective: string;
      exceptions: number;
      pending_skus: string[];
      gates: string[];
      status: string;
      steps: { name: string; done: boolean; detail: string }[];
    };
    invoice?: Invoice;
    invoice_url?: string;
    invoice_is_balance_demo?: boolean;
    invoice_verified?: boolean;
    flagged_fields?: string[];
    evidence?: Evidence[];
    conversation?: { role: string; text: string }[];
    proposal?: {
      sku: string;
      accepted: number;
      damaged: number;
      short: number;
      ordered: number;
      ambiguous: boolean;
      alternative?: Record<string, number>;
    };
    counts?: Count[];
    pending_voice_counts?: Count[];
    count_revision?: number;
    voice_correction?: {
      sku: string;
      before: Omit<Proposal, "sku" | "ordered" | "ambiguous" | "alternative">;
      after: Omit<Proposal, "sku" | "ordered" | "ambiguous" | "alternative">;
      before_claim?: string;
      after_claim?: string;
    };
    reconciliation?: {
      lines: MatchLine[];
      total: string;
      blocking_pack_mismatch: boolean;
    };
    commit?: Commit;
  };
};
export type PO = {
  id: string;
  vendor: { name: string; city: string };
  lines: {
    sku: string;
    quantity: string;
    remaining: string;
    unit_rate: string;
  }[];
};
export type Claim = {
  id: string;
  session_id: string;
  grn_id: string;
  total: string;
  status: string;
  credited_amount: string;
  remaining_amount: string;
  credit_notes: {
    reference: string;
    amount: string;
    actor: string;
    created_at: string;
  }[];
  data: { lines: MatchLine[] };
};
export type Metrics = {
  total_discrepancy_value: string;
  quarantined_units: string;
  open_claims: number;
  audit_event_count: number;
  idempotent_commits: number;
  claims: Claim[];
  backorders: { po_id: string; vendor: string; lines: PO["lines"] }[];
  audit: Audit[];
};
export type Dispatch = {
  message: string;
  erp_payload: Record<string, unknown>;
  printable_html: string;
};
