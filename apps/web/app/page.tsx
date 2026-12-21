"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, ApiError, type DecisionValue, type Job, type JobPage, type Me, safeHref } from "@/lib/api";

const DECISION_STYLE: Record<DecisionValue, string> = {
  eligible: "bg-emerald-100 text-emerald-900 border-emerald-300",
  excluded: "bg-rose-100 text-rose-900 border-rose-300",
  review: "bg-amber-100 text-amber-900 border-amber-300",
};

type JobsState =
  | { kind: "loading" }
  | { kind: "ready"; jobs: Job[] }
  | { kind: "forbidden" }
  | { kind: "error"; message: string };

function JobCard({ job }: { job: Job }) {
  const href = safeHref(job.apply_url);
  const decision = job.decision;
  return (
    <article data-testid="job-card" className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold" data-testid="job-title">{job.title}</h2>
          <p className="text-slate-600" data-testid="job-company">{job.company}</p>
        </div>
        {decision ? (
          <span
            data-testid="decision"
            className={`rounded-full border px-3 py-1 text-sm font-semibold capitalize ${DECISION_STYLE[decision.decision]}`}
          >
            {decision.decision}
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
          <dd className="inline">{job.published_at ? new Date(job.published_at).toLocaleDateString() : "unknown"}</dd>
        </div>
        <div>
          <dt className="inline">Discovered: </dt>
          <dd className="inline">{new Date(job.discovered_at).toLocaleDateString()}</dd>
        </div>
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

function Dashboard() {
  const router = useRouter();
  const params = useSearchParams();
  const [me, setMe] = useState<Me | null>(null);
  const [meError, setMeError] = useState<string | null>(null);
  const [jobs, setJobs] = useState<JobsState>({ kind: "loading" });

  const candidateId = params.get("candidate") ?? me?.candidates[0]?.id ?? null;

  useEffect(() => {
    api<Me>("/me")
      .then(setMe)
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) router.replace("/login");
        else setMeError("Could not reach the API.");
      });
  }, [router]);

  const loadJobs = useCallback(async (id: string) => {
    setJobs({ kind: "loading" });
    try {
      const page = await api<JobPage>(`/jobs?candidate_id=${encodeURIComponent(id)}`);
      setJobs({ kind: "ready", jobs: page.items });
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) setJobs({ kind: "forbidden" });
      else if (err instanceof ApiError && err.status === 401) router.replace("/login");
      else setJobs({ kind: "error", message: "Jobs could not be loaded." });
    }
  }, [router]);

  useEffect(() => {
    if (me && candidateId) void loadJobs(candidateId);
  }, [me, candidateId, loadJobs]);

  async function logout() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  if (meError) return <p role="alert" className="p-8 text-red-700">{meError}</p>;
  if (!me) return <p className="p-8 text-slate-500">Loading…</p>;

  return (
    <main className="mx-auto max-w-3xl p-6">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-2xl font-bold">Leo Job Hunter</h1>
        <div className="flex items-center gap-3 text-sm">
          <span data-testid="user">{me.display_name}</span>
          <button onClick={logout} className="rounded border border-slate-300 px-3 py-1">Sign out</button>
        </div>
      </header>

      {me.candidates.length === 0 ? (
        <p>You do not have access to any candidate yet.</p>
      ) : (
        <label className="mb-6 block text-sm font-medium">
          Candidate
          <select
            data-testid="candidate-select"
            value={candidateId ?? ""}
            onChange={(e) => router.replace(`/?candidate=${encodeURIComponent(e.target.value)}`)}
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

      <section aria-live="polite" className="space-y-4">
        {jobs.kind === "loading" && <p className="text-slate-500">Loading jobs…</p>}
        {jobs.kind === "forbidden" && (
          <p role="alert" data-testid="not-available" className="text-red-700">
            This candidate is not available to you.
          </p>
        )}
        {jobs.kind === "error" && <p role="alert" className="text-red-700">{jobs.message}</p>}
        {jobs.kind === "ready" && jobs.jobs.length === 0 && <p className="text-slate-500">No jobs yet for this candidate.</p>}
        {jobs.kind === "ready" && jobs.jobs.map((job) => <JobCard key={job.id} job={job} />)}
      </section>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<p className="p-8 text-slate-500">Loading…</p>}>
      <Dashboard />
    </Suspense>
  );
}
