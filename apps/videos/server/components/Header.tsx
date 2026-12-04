"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { CATEGORY_META } from "@/lib/categories";
import { formatMinutes, localDate } from "@/lib/dates";
import { minutesToday, useHistory, useHydrated, useSettings } from "@/lib/store";
import { CATEGORIES, type Category } from "@/lib/types";
import Logo from "./Logo";

function SearchForm({ defaultQuery }: { defaultQuery?: string }) {
  const router = useRouter();
  return (
    <form
      className="search"
      role="search"
      onSubmit={(e) => {
        e.preventDefault();
        const q = String(new FormData(e.currentTarget).get("q") ?? "").trim();
        if (q) router.push(`/results?q=${encodeURIComponent(q)}`);
      }}
    >
      <label htmlFor="search-q" className="sr-only">
        Search YouTube
      </label>
      <input
        id="search-q"
        key={defaultQuery}
        name="q"
        type="search"
        className="search-input"
        placeholder="Search"
        defaultValue={defaultQuery}
        maxLength={120}
        autoComplete="off"
      />
      <button type="submit" className="search-btn" aria-label="Search">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <path d="m20 20-3.5-3.5" />
        </svg>
      </button>
    </form>
  );
}

/** Today's minutes against the budget, split by category. */
function BudgetPill() {
  const history = useHistory();
  const settings = useSettings();
  const today = localDate();
  const mins: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
  for (const h of history) {
    if (h.date === today && h.status === "watched") mins[h.category] += h.minutes;
  }
  const total = minutesToday(history, today);
  const budget = settings.budgetMin;
  const over = total >= budget;
  return (
    <Link
      href="/mix"
      className="budget-pill"
      data-over={over || undefined}
      aria-label={`${total} of ${budget} minutes watched today${over ? ", budget reached" : ""}. Open today's mix.`}
    >
      <span className="budget-bar" aria-hidden="true">
        {CATEGORIES.map((c) => (
          <span
            key={c}
            style={{
              width: `${Math.min(100, (mins[c] / budget) * 100)}%`,
              background: CATEGORY_META[c].color,
            }}
          />
        ))}
      </span>
      <span>
        {over ? "Budget reached · " : ""}
        <strong>{formatMinutes(total)}</strong> / {formatMinutes(budget)}
      </span>
    </Link>
  );
}

/** Static header markup; also the Suspense fallback before the URL is known. */
export function HeaderView({ query, children }: { query?: string; children?: React.ReactNode }) {
  return (
    <header className="site-header">
      <Link href="/" className="brand">
        <Logo />
        <span>mediaOS</span>
      </Link>
      <SearchForm defaultQuery={query} />
      <div className="header-meta">{children}</div>
    </header>
  );
}

export default function Header() {
  const pathname = usePathname();
  const params = useSearchParams();
  const hydrated = useHydrated();
  return (
    <HeaderView query={pathname === "/results" ? (params.get("q") ?? undefined) : undefined}>
      {hydrated && <BudgetPill />}
    </HeaderView>
  );
}
