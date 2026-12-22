"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type Me, type NotificationList } from "@/lib/api";

const LINKS = [
  { href: "/", label: "Jobs" },
  { href: "/review", label: "Review" },
  { href: "/employers", label: "Employers" },
  { href: "/alerts", label: "Alerts" },
];

export function AppHeader({ me }: { me: Me }) {
  const router = useRouter();
  const pathname = usePathname();
  const [unread, setUnread] = useState<number | null>(null);
  useEffect(() => {
    api<NotificationList>("/notifications?unread_only=true")
      .then((l) => setUnread(l.unread))
      .catch(() => setUnread(null));
  }, [pathname]);
  const links = me.is_admin ? [...LINKS, { href: "/pilot", label: "Pilot" }] : LINKS;

  async function logout() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  return (
    <header className="mb-6 flex flex-wrap items-center justify-between gap-4">
      <div className="flex items-center gap-6">
        <h1 className="text-2xl font-bold">Leo Job Hunter</h1>
        <nav aria-label="Main" className="flex gap-4 text-sm">
          {links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              aria-current={pathname === link.href ? "page" : undefined}
              className={pathname === link.href ? "font-semibold underline" : "text-slate-600 hover:underline"}
            >
              {link.label}
              {link.href === "/alerts" && unread ? (
                <span data-testid="unread-count" aria-label={`${unread} new`} className="ml-1 rounded-full bg-emerald-600 px-1.5 text-xs text-white">
                  {unread}
                </span>
              ) : null}
            </Link>
          ))}
        </nav>
      </div>
      <div className="flex items-center gap-3 text-sm">
        <span data-testid="user">{me.display_name}</span>
        <button onClick={logout} className="rounded border border-slate-300 px-3 py-1">
          Sign out
        </button>
      </div>
    </header>
  );
}
