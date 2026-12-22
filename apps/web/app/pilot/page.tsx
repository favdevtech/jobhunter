"use client";

import { useEffect, useState } from "react";
import { AppHeader } from "@/components/AppHeader";
import { api, ApiError, type PilotReport } from "@/lib/api";
import { useMe } from "@/lib/useMe";

const SECTIONS: [string, string][] = [
  ["collections", "Collection runs"],
  ["duplicates", "Duplicates"],
  ["stale_links", "Stale links"],
  ["eligibility_reviews", "Reviewed decisions"],
  ["time_to_discovery_hours", "Time to discovery (hours)"],
  ["resources", "Resources"],
];

export default function PilotPage() {
  const { me, error } = useMe();
  const [report, setReport] = useState<PilotReport | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    if (!me) return;
    api<PilotReport>("/pilot/report")
      .then(setReport)
      .catch((err) => setLoadError(err instanceof ApiError && err.status === 403 ? "Only admins can see the pilot report." : "Could not load the report."));
  }, [me]);

  if (error) return <p role="alert" className="p-8 text-red-700">{error}</p>;
  if (!me) return <p className="p-8">Loading…</p>;

  return (
    <main className="mx-auto max-w-5xl p-6">
      <AppHeader me={me} />
      <h2 className="mb-3 text-xl font-semibold">Pilot report</h2>
      {loadError && <p role="alert" className="text-red-700">{loadError}</p>}
      {report && (
        <>
          <p
            data-testid="pilot-status"
            className={`mb-4 rounded p-3 text-sm ${report.status === "pending" ? "bg-amber-50 text-amber-900" : "bg-emerald-50 text-emerald-900"}`}
          >
            <strong>{report.status === "pending" ? "Pending" : "Measured"}.</strong> {report.status_note} Window: last {report.window_days} days.
          </p>
          <table className="mb-6 text-sm" aria-label="Coverage">
            <thead>
              <tr><th className="pr-6 text-left">Coverage</th><th className="text-right">Employers</th></tr>
            </thead>
            <tbody>
              <tr><td className="pr-6">Planned</td><td data-testid="planned" className="text-right">{report.coverage.planned_employers}</td></tr>
              <tr><td className="pr-6">Configured (active live boards)</td><td className="text-right">{report.coverage.configured_employers}</td></tr>
              <tr><td className="pr-6">Measured (complete successful run)</td><td data-testid="measured" className="text-right">{report.coverage.measured_employers}</td></tr>
            </tbody>
          </table>
          <div className="grid gap-4 sm:grid-cols-2">
            {SECTIONS.map(([key, label]) => {
              const values = (report[key] ?? {}) as Record<string, unknown>;
              const entries = Object.entries(values);
              return (
                <section key={key} className="rounded border border-slate-200 bg-white p-3">
                  <h3 className="mb-1 font-medium">{label}</h3>
                  {entries.length === 0 ? (
                    <p className="text-sm text-slate-500">None yet.</p>
                  ) : (
                    <dl className="grid grid-cols-[1fr_auto] gap-x-3 text-sm">
                      {entries.map(([k, v]) => (
                        <div key={k} className="contents">
                          <dt className="text-slate-600">{k.replaceAll("_", " ")}</dt>
                          <dd className="text-right">{v === null ? "n/a" : String(v)}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                </section>
              );
            })}
          </div>
        </>
      )}
    </main>
  );
}
