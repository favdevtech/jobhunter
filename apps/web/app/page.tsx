"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, KeyboardEvent, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AppHeader } from "@/components/AppHeader";
import { api, ApiError, type Company, type DecisionValue, type Job, type JobPage, safeHref } from "@/lib/api";
import { useMe } from "@/lib/useMe";

const DECISION_STYLE: Record<DecisionValue, string> = {
  eligible: "bg-emerald-100 text-emerald-900 border-emerald-300",
  excluded: "bg-rose-100 text-rose-900 border-rose-300",
  review: "bg-amber-100 text-amber-900 border-amber-300",
};

const VIEWS = [
  { id: "all", label: "All" },
  { id: "new", label: "New (7 days)" },
  { id: "eligible", label: "Eligible" },
  { id: "review", label: "Needs review" },
  { id: "excluded", label: "Excluded" },
] as const;

// URL parameters that become API filters, in a fixed order.
const FILTER_KEYS = [
  "q", "country", "company_id", "technology", "max_age_days", "salary_known", "min_salary",
  "seniority", "contract", "direct",
] as const;
type FilterKey = (typeof FILTER_KEYS)[number];
type Filters = Partial<Record<FilterKey, string>>;

type ListState =
  | { kind: "loading" }
  | { kind: "ready"; jobs: Job[]; total: number; cursor: string | null; loadingMore: boolean }
  | { kind: "forbidden" }
  | { kind: "error"; message: string };

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleDateString() : "unknown";
}

function salaryText(salary: Record<string, unknown> | null): string | null {
  if (!salary) return null;
  if (typeof salary.summary === "string") return salary.summary;
  const { min, max, currency } = salary as { min?: number; max?: number; currency?: string };
  if (min == null && max == null) return null;
  const range = min != null && max != null ? `${min}–${max}` : String(min ?? max);
  return `${range} ${currency ?? ""}`.trim();
}

function JobCard({ job }: { job: Job }) {
  const href = safeHref(job.apply_url);
  const decision = job.decision;
  const salary = salaryText(job.salary);
  return (
    <article
      data-testid="job-card"
      tabIndex={0}
      aria-labelledby={`job-${job.id}`}
      className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm outline-none focus-visible:ring-2 focus-visible:ring-blue-600"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id={`job-${job.id}`} className="text-lg font-semibold" data-testid="job-title">{job.title}</h2>
          <p className="text-slate-600" data-testid="job-company">{job.company}</p>
          {job.location_text && <p className="text-sm text-slate-500">{job.location_text}</p>}
        </div>
        {decision ? (
          <span
            data-testid="decision"
            className={`rounded-full border px-3 py-1 text-sm font-semibold capitalize ${DECISION_STYLE[decision.effective_decision]}`}
          >
            {decision.effective_decision}
            {decision.resolution && <span className="ml-1 text-xs font-normal">(reviewed)</span>}
          </span>
        ) : (
          <span data-testid="decision" className="rounded-full border px-3 py-1 text-sm">not evaluated</span>
        )}
      </div>
      {decision && (
        <div className="mt-4 space-y-2">
          {decision.evidence.length > 0 ? (
            decision.evidence.map((quote) => (
              <blockquote key={quote} data-testid="evidence" className="border-l-4 border-slate-300 pl-3 italic text-slate-700">
                “{quote}”
              </blockquote>
            ))
          ) : (
            <p className="text-sm text-slate-500">No supporting quote found in the posting.</p>
          )}
          <p data-testid="reason" className="text-sm">
            {decision.explanation}{" "}
            <span className="font-mono text-xs text-slate-500">({decision.reason_codes.join(", ")})</span>
          </p>
        </div>
      )}
      <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-500">
        <div>
          <dt className="inline">Published: </dt>
          <dd className="inline" data-testid="published">{formatDate(job.published_at)}</dd>
        </div>
        <div>
          <dt className="inline">Discovered: </dt>
          <dd className="inline">{formatDate(job.discovered_at)}</dd>
        </div>
        {salary && (
          <div>
            <dt className="inline">Salary: </dt>
            <dd className="inline">{salary}</dd>
          </div>
        )}
        {job.seniority && (
          <div>
            <dt className="inline">Seniority: </dt>
            <dd className="inline capitalize">{job.seniority}</dd>
          </div>
        )}
        {job.employment_type && (
          <div>
            <dt className="inline">Contract: </dt>
            <dd className="inline">{job.employment_type}</dd>
          </div>
        )}
      </dl>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer nofollow"
          data-testid="apply-link"
          className="mt-4 inline-block text-sm font-medium text-blue-700 underline"
        >
          Apply on employer site
        </a>
      ) : (
        <p className="mt-4 text-sm text-slate-500">No valid application link.</p>
      )}
    </article>
  );
}

function FiltersForm({
  initial,
  companies,
  onApply,
}: {
  initial: Filters;
  companies: Company[];
  onApply: (f: Filters) => void;
}) {
  const [form, setForm] = useState<Filters>(initial);
  useEffect(() => setForm(initial), [initial]);
  const set = (key: FilterKey) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });

  function submit(event: FormEvent) {
    event.preventDefault();
    onApply(form);
  }

  const input = "mt-1 block w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-sm";
  return (
    <form onSubmit={submit} aria-label="Filters" className="grid gap-3 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-4">
      <label className="text-sm font-medium sm:col-span-2">
        Search
        <input type="search" value={form.q ?? ""} onChange={set("q")} placeholder="Title, employer or description" className={input} />
      </label>
      <label className="text-sm font-medium">
        Country
        <input value={form.country ?? ""} onChange={(e) => setForm({ ...form, country: e.target.value.toUpperCase() })} maxLength={2} placeholder="e.g. PL" className={input} />
      </label>
      <label className="text-sm font-medium">
        Employer
        <select value={form.company_id ?? ""} onChange={set("company_id")} className={input}>
          <option value="">Any</option>
          {companies.map((c) => (
            <option key={c.id} value={c.id}>{c.name}</option>
          ))}
        </select>
      </label>
      <label className="text-sm font-medium">
        Technology
        <input value={form.technology ?? ""} onChange={set("technology")} placeholder="e.g. Python" className={input} />
      </label>
      <label className="text-sm font-medium">
        Posted within
        <select value={form.max_age_days ?? ""} onChange={set("max_age_days")} className={input}>
          <option value="">Any time</option>
          <option value="1">1 day</option>
          <option value="3">3 days</option>
          <option value="7">7 days</option>
          <option value="14">14 days</option>
          <option value="30">30 days</option>
        </select>
      </label>
      <label className="text-sm font-medium">
        Salary
        <select value={form.salary_known ?? ""} onChange={set("salary_known")} className={input}>
          <option value="">Any</option>
          <option value="true">Stated</option>
          <option value="false">Not stated</option>
        </select>
      </label>
      <label className="text-sm font-medium">
        Minimum salary
        <input type="number" min={0} value={form.min_salary ?? ""} onChange={set("min_salary")} className={input} />
      </label>
      <label className="text-sm font-medium">
        Seniority
        <select value={form.seniority ?? ""} onChange={set("seniority")} className={input}>
          <option value="">Any</option>
          {["junior", "mid", "senior", "staff", "principal", "lead"].map((s) => (
            <option key={s} value={s}>{s[0].toUpperCase() + s.slice(1)}</option>
          ))}
        </select>
      </label>
      <label className="text-sm font-medium">
        Contract
        <input value={form.contract ?? ""} onChange={set("contract")} placeholder="e.g. B2B, Full-time" className={input} />
      </label>
      <label className="text-sm font-medium">
        Source
        <select value={form.direct ?? ""} onChange={set("direct")} className={input}>
          <option value="">Any</option>
          <option value="true">Employer job board</option>
          <option value="false">Added manually</option>
        </select>
      </label>
      <div className="flex items-end gap-2">
        <button type="submit" className="rounded bg-slate-900 px-4 py-1.5 text-sm font-medium text-white">Apply</button>
        <button type="button" onClick={() => onApply({})} className="rounded border border-slate-300 px-3 py-1.5 text-sm">
          Clear
        </button>
      </div>
    </form>
  );
}

function Explorer() {
  const router = useRouter();
  const params = useSearchParams();
  const { me, error: meError } = useMe();
  const [list, setList] = useState<ListState>({ kind: "loading" });
  const [companies, setCompanies] = useState<Company[]>([]);
  const resultsRef = useRef<HTMLDivElement>(null);

  const candidateId = params.get("candidate") ?? me?.candidates[0]?.id ?? null;
  const view = params.get("view") ?? "all";
  const filters = useMemo(() => {
    const f: Filters = {};
    for (const key of FILTER_KEYS) {
      const v = params.get(key);
      if (v) f[key] = v;
    }
    return f;
  }, [params]);

  const apiQuery = useMemo(() => {
    const q = new URLSearchParams();
    if (candidateId) q.set("candidate_id", candidateId);
    q.set("view", view);
    for (const [k, v] of Object.entries(filters)) if (v) q.set(k, v);
    return q;
  }, [candidateId, view, filters]);

  function navigate(next: { candidate?: string; view?: string; filters?: Filters }) {
    const q = new URLSearchParams();
    q.set("candidate", next.candidate ?? candidateId ?? "");
    const v = next.view ?? view;
    if (v !== "all") q.set("view", v);
    for (const [k, val] of Object.entries(next.filters ?? filters)) if (val) q.set(k, val);
    router.replace(`/?${q.toString()}`);
  }

  useEffect(() => {
    if (me) api<Company[]>("/companies").then(setCompanies).catch(() => setCompanies([]));
  }, [me]);

  const load = useCallback(
    async (cursor?: string) => {
      if (!cursor) setList({ kind: "loading" });
      else setList((s) => (s.kind === "ready" ? { ...s, loadingMore: true } : s));
      const q = new URLSearchParams(apiQuery);
      q.set("limit", "25");
      if (cursor) q.set("cursor", cursor);
      try {
        const page = await api<JobPage>(`/jobs?${q.toString()}`);
        setList((s) => ({
          kind: "ready",
          jobs: cursor && s.kind === "ready" ? [...s.jobs, ...page.items] : page.items,
          total: page.total,
          cursor: page.next_cursor,
          loadingMore: false,
        }));
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) setList({ kind: "forbidden" });
        else if (err instanceof ApiError && err.status === 401) router.replace("/login");
        else setList({ kind: "error", message: "Jobs could not be loaded." });
      }
    },
    [apiQuery, router],
  );

  useEffect(() => {
    if (me && candidateId) void load();
  }, [me, candidateId, load]);

  function onTabKey(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const next = (index + (event.key === "ArrowRight" ? 1 : VIEWS.length - 1)) % VIEWS.length;
    navigate({ view: VIEWS[next].id });
    document.getElementById(`tab-${VIEWS[next].id}`)?.focus();
  }

  function onResultsKey(event: KeyboardEvent<HTMLDivElement>) {
    if (!["j", "k", "ArrowDown", "ArrowUp"].includes(event.key)) return;
    const target = event.target as HTMLElement;
    if (target.closest("input, select, textarea")) return;
    const cards = Array.from(resultsRef.current?.querySelectorAll<HTMLElement>("[data-testid=job-card]") ?? []);
    if (cards.length === 0) return;
    event.preventDefault();
    const current = cards.indexOf(document.activeElement as HTMLElement);
    const forward = event.key === "j" || event.key === "ArrowDown";
    const next = current === -1 ? 0 : Math.min(cards.length - 1, Math.max(0, current + (forward ? 1 : -1)));
    cards[next].focus();
  }

  if (meError) return <p role="alert" className="p-8 text-red-700">{meError}</p>;
  if (!me) return <p className="p-8 text-slate-500">Loading…</p>;

  return (
    <main className="mx-auto max-w-4xl space-y-5 p-6">
      <a href="#results" className="sr-only focus:not-sr-only focus:underline">Skip to results</a>
      <AppHeader me={me} />

      {me.candidates.length === 0 ? (
        <p>You do not have access to any candidate yet.</p>
      ) : (
        <label className="block text-sm font-medium">
          Candidate
          <select
            data-testid="candidate-select"
            value={candidateId ?? ""}
            onChange={(e) => navigate({ candidate: e.target.value })}
            className="mt-1 block w-full rounded border border-slate-300 bg-white px-3 py-2"
          >
            {!me.candidates.some((c) => c.id === candidateId) && <option value={candidateId ?? ""}>Unavailable candidate</option>}
            {me.candidates.map((c) => (
              <option key={c.id} value={c.id}>
                {c.display_name} ({c.country_code})
              </option>
            ))}
          </select>
        </label>
      )}

      <div role="tablist" aria-label="Job views" className="flex flex-wrap gap-2">
        {VIEWS.map((v, i) => (
          <button
            key={v.id}
            id={`tab-${v.id}`}
            role="tab"
            aria-selected={view === v.id}
            tabIndex={view === v.id ? 0 : -1}
            onKeyDown={(e) => onTabKey(e, i)}
            onClick={() => navigate({ view: v.id })}
            className={`rounded-full border px-3 py-1 text-sm ${view === v.id ? "border-slate-900 bg-slate-900 text-white" : "border-slate-300 bg-white"}`}
          >
            {v.label}
          </button>
        ))}
      </div>

      <FiltersForm initial={filters} companies={companies} onApply={(f) => navigate({ filters: f })} />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <p aria-live="polite" className="text-sm text-slate-600" data-testid="result-count">
          {list.kind === "ready" ? `${list.total} job${list.total === 1 ? "" : "s"}` : ""}
        </p>
        {candidateId && list.kind === "ready" && (
          <a
            href={`/api/v1/exports/jobs.xlsx?${apiQuery.toString()}`}
            download
            data-testid="export-link"
            className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium"
          >
            Export to Excel
          </a>
        )}
      </div>

      <section id="results" ref={resultsRef} tabIndex={-1} onKeyDown={onResultsKey} aria-label="Results" className="space-y-4 outline-none">
        <p className="sr-only">Use j and k or the arrow keys to move between jobs.</p>
        {list.kind === "loading" && <p className="text-slate-500">Loading jobs…</p>}
        {list.kind === "forbidden" && (
          <p role="alert" data-testid="not-available" className="text-red-700">
            This candidate is not available to you.
          </p>
        )}
        {list.kind === "error" && (
          <p role="alert" className="text-red-700">
            {list.message}{" "}
            <button onClick={() => void load()} className="underline">Try again</button>
          </p>
        )}
        {list.kind === "ready" && list.jobs.length === 0 && (
          <p className="text-slate-500" data-testid="empty">No jobs match this view and these filters.</p>
        )}
        {list.kind === "ready" && list.jobs.map((job) => <JobCard key={job.id} job={job} />)}
        {list.kind === "ready" && list.cursor && (
          <button
            onClick={() => void load(list.cursor ?? undefined)}
            disabled={list.loadingMore}
            className="w-full rounded border border-slate-300 bg-white py-2 text-sm disabled:opacity-50"
          >
            {list.loadingMore ? "Loading…" : "Load more"}
          </button>
        )}
      </section>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<p className="p-8 text-slate-500">Loading…</p>}>
      <Explorer />
    </Suspense>
  );
}
