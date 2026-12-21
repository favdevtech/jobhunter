export type Candidate = { id: string; slug: string; display_name: string; country_code: string };
export type Me = { id: string; email: string; display_name: string; candidates: Candidate[] };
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
};
export type Job = {
  id: string;
  title: string;
  company: string;
  apply_url: string;
  required_skills: string[];
  published_at: string | null;
  discovered_at: string;
  status: string;
  decision: Decision | null;
};
export type JobPage = { items: Job[]; next_cursor: string | null };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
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
