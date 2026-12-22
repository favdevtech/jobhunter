"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { AppHeader } from "@/components/AppHeader";
import { api, ApiError, type AppNotification, type NotificationList, type NotificationSettings, safeHref } from "@/lib/api";
import { useMe } from "@/lib/useMe";

function salaryText(p: AppNotification["payload"]): string | null {
  const s = p.salary;
  if (!s) return null;
  if (s.summary) return s.summary;
  if (s.min == null && s.max == null) return null;
  const range = s.min != null && s.max != null ? `${s.min}–${s.max}` : String(s.min ?? s.max);
  return `${range} ${s.currency ?? ""}`.trim();
}

/** Only same-origin explorer links are followed; anything else falls back to the explorer. */
function viewHref(n: AppNotification): string {
  try {
    const url = new URL(n.payload.view_url);
    return `/${url.search}`;
  } catch {
    return `/?candidate=${encodeURIComponent(n.candidate_id)}`;
  }
}

function AlertCard({ note, onChange }: { note: AppNotification; onChange: (n: AppNotification) => void }) {
  const [error, setError] = useState<string | null>(null);
  const p = note.payload;
  const apply = safeHref(p.apply_url);
  const salary = salaryText(p);

  async function act(action: "viewed" | "ignored") {
    setError(null);
    try {
      onChange(await api<AppNotification>(`/notifications/${note.id}/action`, { method: "POST", body: JSON.stringify({ action }) }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save.");
    }
  }

  return (
    <li
      data-testid="alert"
      className={`rounded-lg border bg-white p-4 shadow-sm ${note.action ? "border-slate-200 opacity-70" : "border-emerald-300"}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-xs uppercase tracking-wide text-emerald-700">New eligible job for {p.candidate}</p>
          <h3 className="text-lg font-semibold">{p.title}</h3>
          <p className="text-slate-600">{p.company}</p>
        </div>
        {note.action && (
          <span data-testid="alert-action" className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
            {note.action === "ignored" ? "Ignored" : "Viewed"}
          </span>
        )}
      </div>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 text-sm">
        {p.region && (<><dt className="text-slate-500">Region</dt><dd>{p.region}</dd></>)}
        {salary && (<><dt className="text-slate-500">Salary</dt><dd>{salary}</dd></>)}
        <dt className="text-slate-500">Age</dt>
        <dd>{p.age_basis === "published" ? "Published" : "Discovered"} {p.age_days} day{p.age_days === 1 ? "" : "s"} ago</dd>
      </dl>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
        <Link href={viewHref(note)} onClick={() => void act("viewed")} className="rounded bg-slate-900 px-3 py-1 text-white">
          View
        </Link>
        {apply && (
          <a href={apply} target="_blank" rel="noopener noreferrer nofollow" className="text-blue-700 underline">
            Open posting
          </a>
        )}
        {!note.action && (
          <button onClick={() => void act("ignored")} className="rounded border border-slate-300 px-3 py-1">
            Ignore
          </button>
        )}
        <button disabled title="Application preparation arrives in V2" className="cursor-not-allowed rounded border border-slate-200 px-3 py-1 text-slate-400">
          Prepare (available in V2)
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
    </li>
  );
}

function SettingsForm() {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [status, setStatus] = useState<string | null>(null);

  useEffect(() => {
    api<NotificationSettings>("/me/notification-settings").then(setSettings).catch(() => setStatus("Could not load settings."));
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!settings) return;
    setStatus(null);
    try {
      const saved = await api<NotificationSettings>("/me/notification-settings", {
        method: "PUT",
        body: JSON.stringify({
          dashboard_enabled: settings.dashboard_enabled,
          telegram_enabled: settings.telegram_enabled,
          telegram_chat_id: settings.telegram_chat_id || null,
        }),
      });
      setSettings(saved);
      setStatus("Saved.");
    } catch (err) {
      setStatus(err instanceof ApiError ? err.message : "Could not save settings.");
    }
  }

  if (!settings) return status ? <p className="text-sm text-red-700">{status}</p> : null;
  return (
    <form onSubmit={save} aria-labelledby="alert-settings" className="rounded-lg border border-slate-200 bg-white p-4">
      <h3 id="alert-settings" className="font-semibold">Alert channels</h3>
      <label className="mt-2 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={settings.dashboard_enabled} onChange={(e) => setSettings({ ...settings, dashboard_enabled: e.target.checked })} />
        Dashboard alerts
      </label>
      <label className="mt-2 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={settings.telegram_enabled} onChange={(e) => setSettings({ ...settings, telegram_enabled: e.target.checked })} />
        Telegram
      </label>
      <label className="mt-2 block text-sm">
        Telegram chat id
        <input
          value={settings.telegram_chat_id ?? ""}
          onChange={(e) => setSettings({ ...settings, telegram_chat_id: e.target.value })}
          inputMode="numeric"
          className="mt-1 block w-48 rounded border border-slate-300 px-2 py-1"
        />
      </label>
      <p data-testid="telegram-transport" className="mt-2 text-xs text-slate-500">
        {settings.telegram_transport === "live"
          ? "Telegram messages are sent through the configured bot."
          : "Test transport: Telegram messages are recorded locally and never sent."}
      </p>
      <button className="mt-3 rounded bg-slate-900 px-3 py-1 text-sm text-white">Save</button>
      {status && <p role="status" className="mt-2 text-sm">{status}</p>}
    </form>
  );
}

export default function AlertsPage() {
  const { me, error } = useMe();
  const [list, setList] = useState<NotificationList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(() => {
    api<NotificationList>("/notifications").then(setList).catch(() => setLoadError("Could not load alerts."));
  }, []);
  useEffect(() => {
    if (me) load();
  }, [me, load]);

  if (error) return <p role="alert" className="p-8 text-red-700">{error}</p>;
  if (!me) return <p className="p-8">Loading…</p>;

  function replace(n: AppNotification) {
    setList((l) =>
      l && { items: l.items.map((x) => (x.id === n.id ? n : x)), unread: l.items.filter((x) => (x.id === n.id ? !n.action : !x.action)).length },
    );
  }

  return (
    <main className="mx-auto max-w-5xl p-6">
      <AppHeader me={me} />
      <div className="grid gap-6 md:grid-cols-[1fr_18rem]">
        <section aria-labelledby="alerts-heading">
          <h2 id="alerts-heading" className="mb-3 text-xl font-semibold">
            Alerts {list && <span className="text-sm font-normal text-slate-500">({list.unread} new)</span>}
          </h2>
          {loadError && <p role="alert" className="text-red-700">{loadError}</p>}
          {list && list.items.length === 0 && <p className="text-slate-600">No alerts yet. New eligible jobs appear here.</p>}
          <ul className="space-y-3">
            {list?.items.map((n) => <AlertCard key={n.id} note={n} onChange={replace} />)}
          </ul>
        </section>
        <aside>
          <SettingsForm />
        </aside>
      </div>
    </main>
  );
}
