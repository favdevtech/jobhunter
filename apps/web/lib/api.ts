export type Candidate = { id: string; slug: string; display_name: string; country_code: string };
export type Me = { id: string; email: string; display_name: string; is_admin: boolean; candidates: Candidate[] };
export type DecisionValue = "eligible" | "excluded" | "review";
export type Decision = {
  candidate_id: string;
  decision: DecisionValue;
  reason_codes: string[];
  rule_ids: string[];
  evidence: string[];
  explanation: string;
  rule_version: string;
  decided_at: string;
  resolution: DecisionValue | null;
  resolved_at: string | null;
  effective_decision: DecisionValue;
};
export type Job = {
  id: string;
  title: string;
  company: string;
  apply_url: string;
  required_skills: string[];
  salary: Record<string, unknown> | null;
  location_text: string | null;
  workplace_type: string | null;
  employment_type: string | null;
  seniority: string | null;
  countries: string[] | null;
  published_at: string | null;
  discovered_at: string;
  status: string;
  decision: Decision | null;
};
export type JobPage = { items: Job[]; next_cursor: string | null; total: number };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const isForm = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const response = await fetch(`/api/v1${path}`, {
    credentials: "same-origin",
    headers: isForm ? {} : { "Content-Type": "application/json" },
    ...init,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (Array.isArray(body?.detail) && typeof body.detail[0]?.msg === "string") detail = body.detail[0].msg;
    } catch {
      // keep statusText
    }
    throw new ApiError(response.status, detail);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

/** Only render http(s) links from untrusted job data. */
export function safeHref(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

export type SourceSummary = {
  id: string;
  provider: string;
  board_identifier: string;
  is_active: boolean;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  next_run_at: string | null;
  consecutive_failures: number;
};
export type Run = {
  id: string;
  status: string;
  attempts: number;
  records_seen: number;
  created: number;
  updated: number;
  error_summary: string | null;
};
export type Company = {
  id: string;
  name: string;
  domain: string | null;
  careers_url: string | null;
  headquarters: string | null;
  hiring_countries: string[] | null;
  b2b: boolean | null;
  priority: string;
  sources: SourceSummary[];
};
export type PreviewRow = {
  row: number;
  status: "valid" | "changed" | "duplicate" | "invalid";
  reasons: string[];
  changes: string[];
  data: Record<string, unknown>;
};
export type Preview = {
  id: string;
  filename: string;
  status: string;
  summary: Record<string, number>;
  rows: PreviewRow[];
  expires_at: string;
};

export type ReviewItem = {
  match_id: string;
  job_id: string;
  title: string;
  company: string;
  apply_url: string;
  reason_codes: string[];
  evidence: string[];
  explanation: string;
  posting_text: string;
  decided_at: string;
};
export type CandidateDetail = {
  id: string;
  slug: string;
  display_name: string;
  country_code: string;
  timezone: string;
  timezone_is_default: boolean;
  remote_only: boolean;
  b2b_available: boolean | null;
  work_authorizations: string[];
  version: number;
};
export type DuplicatePair = {
  id: string;
  reason: string;
  job_title: string;
  other_job_title: string;
  company: string;
};

/** Split posting text into sentences the same way the rules do. */
export function sentences(text: string): string[] {
  return (text.match(/[^.!?\n]+[.!?]?/g) ?? []).map((s) => s.trim()).filter(Boolean);
}

export type SourceHealth = {
  source_id: string;
  company: string;
  provider: string;
  board_identifier: string;
  health: "healthy" | "partial" | "failing" | "retrying" | "never_run" | "inactive";
  last_attempt_at: string | null;
  last_success_at: string | null;
  next_run_at: string | null;
  consecutive_failures: number;
  last_error: string | null;
  last_run: { status: string; records_seen: number; created: number; finished_at: string | null } | null;
};

export type AlertPayload = {
  title: string;
  company: string;
  region: string | null;
  salary: { min?: number | null; max?: number | null; currency?: string | null; summary?: string } | null;
  age_days: number;
  age_basis: "published" | "discovered";
  apply_url: string;
  view_url: string;
  candidate: string;
};
export type AppNotification = {
  id: string;
  event: string;
  job_id: string;
  candidate_id: string;
  payload: AlertPayload;
  created_at: string;
  read_at: string | null;
  action: "viewed" | "ignored" | null;
};
export type NotificationList = { items: AppNotification[]; unread: number };
export type NotificationSettings = {
  dashboard_enabled: boolean;
  telegram_enabled: boolean;
  telegram_chat_id: string | null;
  telegram_transport: "test" | "live";
};
export type PilotReport = {
  status: "measured" | "pending";
  status_note: string;
  window_days: number;
  generated_at: string;
  coverage: {
    planned_employers: number;
    configured_employers: number;
    measured_employers: number;
    all_employers: number;
  };
  [section: string]: unknown;
};
