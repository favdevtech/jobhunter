"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { AppHeader } from "@/components/AppHeader";
import { api, ApiError, type Company, type Preview, type Run, type SourceHealth, type SourceSummary, safeHref } from "@/lib/api";
import { useMe } from "@/lib/useMe";

const STATUS_STYLE: Record<string, string> = {
  valid: "bg-emerald-100 text-emerald-900",
  changed: "bg-blue-100 text-blue-900",
  duplicate: "bg-slate-100 text-slate-700",
  invalid: "bg-rose-100 text-rose-900",
};

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "never";
}

function WorkbookImport({ onApplied }: { onApplied: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onPreview(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    const body = new FormData();
    body.append("file", file);
    try {
      setPreview(await api<Preview>("/companies/import", { method: "POST", body }));
    } catch (err) {
      setPreview(null);
      setError(errorText(err, "The workbook could not be read."));
    } finally {
      setBusy(false);
    }
  }

  async function onConfirm() {
    if (!preview) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api<{ companies_created: number; sources_created: number; companies_updated: number }>(
        `/companies/import/${preview.id}/confirm`,
        { method: "POST" },
      );
      setMessage(
        `Imported: ${result.companies_created} new employers, ${result.sources_created} new boards, ${result.companies_updated} updated employers.`,
      );
      setPreview(null);
      onApplied();
    } catch (err) {
      setError(errorText(err, "The import could not be applied."));
    } finally {
      setBusy(false);
    }
  }

  const applicable = preview ? (preview.summary.valid ?? 0) + (preview.summary.changed ?? 0) : 0;

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="mb-1 text-lg font-semibold">Import employers</h2>
      <p className="mb-4 text-sm text-slate-600">
        Upload an .xlsx file with columns company_name, domain, careers_url, provider and board_identifier. Optional:
        headquarters, industry, size, remote_policy, hiring_countries, b2b, priority. Nothing changes until you confirm.
      </p>
      <form onSubmit={onPreview} className="flex flex-wrap items-end gap-3">
        <label className="text-sm font-medium">
          Workbook
          <input
            type="file"
            accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="mt-1 block text-sm"
            data-testid="workbook-input"
          />
        </label>
        <button type="submit" disabled={!file || busy} className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
          Preview
        </button>
      </form>
      {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}</p>}
      {message && <p role="status" data-testid="import-message" className="mt-3 text-sm text-emerald-800">{message}</p>}
      {preview && (
        <div className="mt-4" data-testid="import-preview">
          <p className="mb-2 text-sm">
            {Object.entries(preview.summary)
              .filter(([k]) => k !== "total")
              .map(([k, v]) => `${v} ${k}`)
              .join(" · ")}{" "}
            of {preview.summary.total} rows
          </p>
          <div className="max-h-96 overflow-auto rounded border border-slate-200">
            <table className="w-full text-left text-sm">
              <thead className="sticky top-0 bg-slate-100">
                <tr>
                  <th className="px-2 py-1">Row</th>
                  <th className="px-2 py-1">Status</th>
                  <th className="px-2 py-1">Employer</th>
                  <th className="px-2 py-1">Board</th>
                  <th className="px-2 py-1">Details</th>
                </tr>
              </thead>
              <tbody>
                {preview.rows.map((row) => (
                  <tr key={row.row} className="border-t border-slate-100 align-top">
                    <td className="px-2 py-1">{row.row}</td>
                    <td className="px-2 py-1">
                      <span className={`rounded px-2 py-0.5 text-xs font-semibold ${STATUS_STYLE[row.status]}`}>{row.status}</span>
                    </td>
                    <td className="px-2 py-1">{String(row.data.company_name ?? "")}</td>
                    <td className="px-2 py-1 font-mono text-xs">
                      {String(row.data.provider ?? "")}/{String(row.data.board_identifier ?? "")}
                    </td>
                    <td className="px-2 py-1 text-xs">
                      {row.changes.length > 0 && <div>Changed: {row.changes.join(", ")}</div>}
                      {row.reasons.map((r) => (
                        <div key={r}>{r}</div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-3 flex gap-3">
            <button
              onClick={onConfirm}
              disabled={busy || applicable === 0}
              className="rounded bg-emerald-700 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            >
              Apply {applicable} row{applicable === 1 ? "" : "s"}
            </button>
            <button onClick={() => setPreview(null)} className="rounded border border-slate-300 px-4 py-2 text-sm">
              Discard
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

function ManualJobForm() {
  const [form, setForm] = useState({ company: "", title: "", url: "", location_text: "", description: "" });
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ created: boolean }>("/jobs/manual", {
        method: "POST",
        body: JSON.stringify({ ...form, location_text: form.location_text || null }),
      });
      setMessage(result.created ? "Job added and evaluated for every candidate." : "This job already existed; it was updated.");
      setForm({ company: "", title: "", url: "", location_text: "", description: "" });
    } catch (err) {
      setError(errorText(err, "The job could not be saved."));
    } finally {
      setBusy(false);
    }
  }

  const field = (name: keyof typeof form, label: string, type = "text") => (
    <label className="block text-sm font-medium">
      {label}
      <input
        type={type}
        required={name !== "location_text"}
        value={form[name]}
        onChange={(e) => setForm({ ...form, [name]: e.target.value })}
        className="mt-1 block w-full rounded border border-slate-300 px-3 py-2"
      />
    </label>
  );

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="mb-1 text-lg font-semibold">Add a job manually</h2>
      <p className="mb-4 text-sm text-slate-600">
        Paste the description of a job you found. The link is checked but not fetched.
      </p>
      <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-2">
        {field("company", "Employer")}
        {field("title", "Job title")}
        {field("url", "Job URL", "url")}
        {field("location_text", "Location (as written in the posting)")}
        <label className="block text-sm font-medium sm:col-span-2">
          Description
          <textarea
            required
            rows={6}
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
            className="mt-1 block w-full rounded border border-slate-300 px-3 py-2"
          />
        </label>
        <div className="sm:col-span-2">
          <button type="submit" disabled={busy} className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
            Add job
          </button>
          {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
          {message && <p role="status" className="mt-2 text-sm text-emerald-800">{message}</p>}
        </div>
      </form>
    </section>
  );
}

const COLLECTABLE = new Set(["greenhouse", "lever", "ashby"]);
const HEALTH_STYLE: Record<string, string> = {
  healthy: "bg-emerald-100 text-emerald-900",
  partial: "bg-amber-100 text-amber-900",
  retrying: "bg-amber-100 text-amber-900",
  failing: "bg-rose-100 text-rose-900",
  never_run: "bg-slate-100 text-slate-700",
  inactive: "bg-slate-100 text-slate-500",
};

function SourceHealthTable() {
  const [rows, setRows] = useState<SourceHealth[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<SourceHealth[]>("/sources/health")
      .then(setRows)
      .catch((err) => setError(errorText(err, "Source health could not be loaded.")));
  }, []);
  return (
    <section aria-live="polite">
      <h2 className="mb-3 text-lg font-semibold">Source health</h2>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {!rows && !error && <p className="text-slate-500">Loading…</p>}
      {rows && rows.length === 0 && <p className="text-slate-500">No job boards yet. Import employers first.</p>}
      {rows && rows.length > 0 && (
        <div className="overflow-x-auto rounded border border-slate-200 bg-white">
          <table className="w-full text-left text-sm" data-testid="source-health">
            <thead className="bg-slate-100">
              <tr>
                <th className="px-3 py-2">Board</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Last success</th>
                <th className="px-3 py-2">Next run</th>
                <th className="px-3 py-2">Last run</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.source_id} className="border-t border-slate-100 align-top">
                  <td className="px-3 py-2">
                    <div className="font-medium">{r.company}</div>
                    <div className="font-mono text-xs">{r.provider}/{r.board_identifier}</div>
                  </td>
                  <td className="px-3 py-2">
                    <span className={`rounded px-2 py-0.5 text-xs font-semibold ${HEALTH_STYLE[r.health]}`}>{r.health.replace("_", " ")}</span>
                    {r.last_error && <div className="mt-1 text-xs text-rose-700">{r.last_error}</div>}
                  </td>
                  <td className="px-3 py-2 text-xs">{formatDate(r.last_success_at)}</td>
                  <td className="px-3 py-2 text-xs">{r.next_run_at ? formatDate(r.next_run_at) : "not scheduled"}</td>
                  <td className="px-3 py-2 text-xs">
                    {r.last_run ? `${r.last_run.status}, ${r.last_run.records_seen} seen, ${r.last_run.created} new` : "none"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function RunButton({ source }: { source: SourceSummary }) {
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      setRun(await api<Run>(`/sources/${source.id}/runs`, { method: "POST" }));
    } catch (err) {
      setError(errorText(err, "Could not start a run."));
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    if (run) setRun(await api<Run>(`/runs/${run.id}`).catch(() => run));
  }

  if (!COLLECTABLE.has(source.provider)) return null;
  return (
    <span className="ml-2 inline-flex items-center gap-2 text-xs">
      <button onClick={start} disabled={busy} className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-50">
        Run now
      </button>
      {run && (
        <button onClick={refresh} className="underline" title="Refresh run status">
          {run.status}
          {run.records_seen > 0 ? ` · ${run.records_seen} seen` : ""}
        </button>
      )}
      {error && <span className="text-rose-700">{error}</span>}
    </span>
  );
}

export default function EmployersPage() {
  const { me, error } = useMe();
  const [companies, setCompanies] = useState<Company[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(() => {
    setLoadError(null);
    api<Company[]>("/companies")
      .then(setCompanies)
      .catch((err) => setLoadError(errorText(err, "Employers could not be loaded.")));
  }, []);

  useEffect(() => {
    if (me) load();
  }, [me, load]);

  if (error) return <p role="alert" className="p-8 text-red-700">{error}</p>;
  if (!me) return <p className="p-8 text-slate-500">Loading…</p>;

  return (
    <main className="mx-auto max-w-5xl space-y-6 p-6">
      <AppHeader me={me} />
      {me.is_admin && <WorkbookImport onApplied={load} />}
      {me.is_admin && <ManualJobForm />}
      <SourceHealthTable />
      <section aria-live="polite">
        <h2 className="mb-3 text-lg font-semibold">Employers and boards</h2>
        {loadError && <p role="alert" className="text-red-700">{loadError}</p>}
        {!companies && !loadError && <p className="text-slate-500">Loading employers…</p>}
        {companies && companies.length === 0 && <p className="text-slate-500">No employers yet.</p>}
        {companies && companies.length > 0 && (
          <div className="overflow-x-auto rounded border border-slate-200 bg-white">
            <table className="w-full text-left text-sm" data-testid="employers-table">
              <thead className="bg-slate-100">
                <tr>
                  <th className="px-3 py-2">Employer</th>
                  <th className="px-3 py-2">Priority</th>
                  <th className="px-3 py-2">Hiring countries</th>
                  <th className="px-3 py-2">Boards</th>
                </tr>
              </thead>
              <tbody>
                {companies.map((c) => {
                  const href = c.careers_url ? safeHref(c.careers_url) : null;
                  return (
                    <tr key={c.id} className="border-t border-slate-100 align-top">
                      <td className="px-3 py-2">
                        <div className="font-medium">{c.name}</div>
                        {href ? (
                          <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-xs text-blue-700 underline">
                            {c.domain ?? "careers"}
                          </a>
                        ) : (
                          <span className="text-xs text-slate-500">{c.domain ?? ""}</span>
                        )}
                      </td>
                      <td className="px-3 py-2 capitalize">{c.priority}</td>
                      <td className="px-3 py-2">{c.hiring_countries === null ? "unknown" : c.hiring_countries.join(", ") || "none"}</td>
                      <td className="px-3 py-2">
                        {c.sources.map((s) => (
                          <div key={s.id} className="mb-1">
                            <span className="font-mono text-xs">
                              {s.provider}/{s.board_identifier}
                            </span>{" "}
                            <span className="text-xs text-slate-500">
                              last success: {formatDate(s.last_success_at)}
                              {s.next_run_at ? ` · next: ${formatDate(s.next_run_at)}` : ""}
                            </span>
                            {me.is_admin && <RunButton source={s} />}
                            {s.last_error && <div className="text-xs text-rose-700">{s.last_error}</div>}
                          </div>
                        ))}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
