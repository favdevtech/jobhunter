"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { AppHeader } from "@/components/AppHeader";
import {
  api,
  ApiError,
  type CandidateDetail,
  type DuplicatePair,
  type ReviewItem,
  safeHref,
  sentences,
} from "@/lib/api";
import { useMe } from "@/lib/useMe";

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

function ReviewCard({ item, onDone }: { item: ReviewItem; onDone: () => void }) {
  const [picked, setPicked] = useState<string[]>(item.evidence.filter((e) => item.posting_text.includes(e)));
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const href = safeHref(item.apply_url);

  function toggle(sentence: string) {
    setPicked((p) => (p.includes(sentence) ? p.filter((s) => s !== sentence) : [...p, sentence]));
  }

  async function resolve(disposition: "eligible" | "excluded") {
    setBusy(true);
    setError(null);
    try {
      await api(`/reviews/${item.match_id}/resolve`, {
        method: "POST",
        body: JSON.stringify({ disposition, evidence: picked, note: note || null }),
      });
      onDone();
    } catch (err) {
      setError(errorText(err, "The decision could not be saved."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article data-testid="review-card" className="rounded-lg border border-amber-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-lg font-semibold">{item.title}</h3>
          <p className="text-slate-600">{item.company}</p>
        </div>
        {href && (
          <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-sm text-blue-700 underline">
            Open posting
          </a>
        )}
      </div>
      <p className="mt-3 text-sm" data-testid="review-reason">
        {item.explanation} <span className="font-mono text-xs text-slate-500">({item.reason_codes.join(", ")})</span>
      </p>
      <fieldset className="mt-4">
        <legend className="mb-2 text-sm font-medium">Select the sentences that support your decision</legend>
        <ul className="space-y-1">
          {sentences(item.posting_text).map((s, i) => (
            <li key={`${i}-${s}`}>
              <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" checked={picked.includes(s)} onChange={() => toggle(s)} className="mt-1" />
                <span className={item.evidence.includes(s) ? "font-medium" : ""}>{s}</span>
              </label>
            </li>
          ))}
        </ul>
      </fieldset>
      <label className="mt-3 block text-sm font-medium">
        Note (optional)
        <input value={note} onChange={(e) => setNote(e.target.value)} className="mt-1 block w-full rounded border border-slate-300 px-3 py-1.5" />
      </label>
      {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
      <div className="mt-3 flex gap-3">
        <button
          onClick={() => resolve("eligible")}
          disabled={busy || picked.length === 0}
          className="rounded bg-emerald-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          Mark eligible
        </button>
        <button
          onClick={() => resolve("excluded")}
          disabled={busy || picked.length === 0}
          className="rounded bg-rose-700 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
        >
          Mark excluded
        </button>
      </div>
    </article>
  );
}

function ProfileForm({ candidateId, onSaved }: { candidateId: string; onSaved: () => void }) {
  const [detail, setDetail] = useState<CandidateDetail | null>(null);
  const [form, setForm] = useState({ country_code: "", timezone: "", b2b: "unknown", work_authorizations: "" });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<CandidateDetail>(`/candidates/${candidateId}`)
      .then((d) => {
        setDetail(d);
        setForm({
          country_code: d.country_code,
          timezone: d.timezone_is_default ? "" : d.timezone,
          b2b: d.b2b_available === null ? "unknown" : d.b2b_available ? "yes" : "no",
          work_authorizations: d.work_authorizations.join(", "),
        });
      })
      .catch((err) => setError(errorText(err, "Profile could not be loaded.")));
  }, [candidateId]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const result = await api<{ decisions_recomputed: number }>(`/candidates/${candidateId}`, {
        method: "PATCH",
        body: JSON.stringify({
          country_code: form.country_code,
          timezone: form.timezone || null,
          b2b_available: form.b2b === "unknown" ? null : form.b2b === "yes",
          work_authorizations: form.work_authorizations
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      });
      setMessage(`Saved. ${result.decisions_recomputed} decisions were recomputed.`);
      onSaved();
    } catch (err) {
      setError(errorText(err, "The profile could not be saved."));
    }
  }

  if (!detail) return error ? <p role="alert" className="text-red-700">{error}</p> : null;
  return (
    <form onSubmit={onSubmit} className="grid gap-3 rounded-lg border border-slate-200 bg-white p-5 shadow-sm sm:grid-cols-4">
      <h2 className="text-lg font-semibold sm:col-span-4">Eligibility facts for {detail.display_name}</h2>
      <label className="text-sm font-medium">
        Country of residence
        <input
          value={form.country_code}
          maxLength={2}
          onChange={(e) => setForm({ ...form, country_code: e.target.value.toUpperCase() })}
          className="mt-1 block w-full rounded border border-slate-300 px-3 py-1.5 uppercase"
        />
      </label>
      <label className="text-sm font-medium">
        Time zone
        <input
          value={form.timezone}
          placeholder={detail.timezone_is_default ? `${detail.timezone} (default)` : ""}
          onChange={(e) => setForm({ ...form, timezone: e.target.value })}
          className="mt-1 block w-full rounded border border-slate-300 px-3 py-1.5"
        />
      </label>
      <label className="text-sm font-medium">
        Works on B2B contracts
        <select value={form.b2b} onChange={(e) => setForm({ ...form, b2b: e.target.value })} className="mt-1 block w-full rounded border border-slate-300 bg-white px-3 py-1.5">
          <option value="unknown">Unknown</option>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </select>
      </label>
      <label className="text-sm font-medium">
        Verified work rights (country codes)
        <input
          value={form.work_authorizations}
          placeholder="e.g. DE, GB"
          onChange={(e) => setForm({ ...form, work_authorizations: e.target.value })}
          className="mt-1 block w-full rounded border border-slate-300 px-3 py-1.5"
        />
      </label>
      <div className="sm:col-span-4">
        <button type="submit" className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white">
          Save and recompute
        </button>
        {message && <span role="status" className="ml-3 text-sm text-emerald-800">{message}</span>}
        {error && <span role="alert" className="ml-3 text-sm text-red-700">{error}</span>}
      </div>
    </form>
  );
}

function Duplicates() {
  const [pairs, setPairs] = useState<DuplicatePair[] | null>(null);
  const load = useCallback(() => {
    api<DuplicatePair[]>("/duplicates").then(setPairs).catch(() => setPairs([]));
  }, []);
  useEffect(load, [load]);

  async function resolve(id: string, same: boolean) {
    await api(`/duplicates/${id}/resolve`, { method: "POST", body: JSON.stringify({ same_opening: same }) }).catch(() => undefined);
    load();
  }

  if (!pairs || pairs.length === 0) return null;
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="mb-3 text-lg font-semibold">Possible duplicate openings</h2>
      <ul className="space-y-2 text-sm">
        {pairs.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center justify-between gap-2">
            <span>
              <strong>{p.company}</strong>: “{p.job_title}” and “{p.other_job_title}” ({p.reason})
            </span>
            <span className="flex gap-2">
              <button onClick={() => resolve(p.id, true)} className="rounded border border-slate-300 px-2 py-0.5">
                Same opening
              </button>
              <button onClick={() => resolve(p.id, false)} className="rounded border border-slate-300 px-2 py-0.5">
                Different
              </button>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function ReviewPage() {
  const { me, error } = useMe();
  const [candidateId, setCandidateId] = useState<string | null>(null);
  const [items, setItems] = useState<ReviewItem[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    if (me && !candidateId && me.candidates.length > 0) setCandidateId(me.candidates[0].id);
  }, [me, candidateId]);

  const load = useCallback(() => {
    if (!candidateId) return;
    setItems(null);
    setLoadError(null);
    api<ReviewItem[]>(`/reviews?candidate_id=${encodeURIComponent(candidateId)}`)
      .then(setItems)
      .catch((err) => setLoadError(errorText(err, "The review queue could not be loaded.")));
  }, [candidateId]);
  useEffect(load, [load]);

  if (error) return <p role="alert" className="p-8 text-red-700">{error}</p>;
  if (!me) return <p className="p-8 text-slate-500">Loading…</p>;

  return (
    <main className="mx-auto max-w-4xl space-y-6 p-6">
      <AppHeader me={me} />
      <label className="block text-sm font-medium">
        Candidate
        <select
          data-testid="review-candidate"
          value={candidateId ?? ""}
          onChange={(e) => setCandidateId(e.target.value)}
          className="mt-1 block w-full rounded border border-slate-300 bg-white px-3 py-2"
        >
          {me.candidates.map((c) => (
            <option key={c.id} value={c.id}>
              {c.display_name} ({c.country_code})
            </option>
          ))}
        </select>
      </label>
      {candidateId && <ProfileForm key={candidateId} candidateId={candidateId} onSaved={load} />}
      <section aria-live="polite" className="space-y-4">
        <h2 className="text-lg font-semibold">Needs review</h2>
        {loadError && <p role="alert" className="text-red-700">{loadError}</p>}
        {!items && !loadError && <p className="text-slate-500">Loading…</p>}
        {items && items.length === 0 && <p className="text-slate-500">Nothing to review for this candidate.</p>}
        {items?.map((item) => <ReviewCard key={item.match_id} item={item} onDone={load} />)}
      </section>
      {me.is_admin && <Duplicates />}
    </main>
  );
}
