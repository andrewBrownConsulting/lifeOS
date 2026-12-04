"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLibraryData, useSettings } from "@/lib/store";
import { Avatar } from "./ui";

const ICONS = {
  home: "M3 11.5 12 4l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z",
  mix: "M4 6h16M4 12h10M4 18h7M17 14v6m-3-3h6",
  subs: "M4 5h16v11H4zM8 20h8M10 9v4l3.5-2z",
  history: "M3 12a9 9 0 1 0 3-6.7L3 8m0-5v5h5m4-1v5l3 2",
  later: "M12 7v5l3 2m6-2a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  setup: "M4 7h10m4 0h2M4 17h4m4 0h8M14 4v6m-4 4v6",
};

const MAIN = [
  { href: "/", label: "Home", icon: ICONS.home },
  { href: "/mix", label: "Today's mix", icon: ICONS.mix },
  { href: "/subscriptions", label: "Subscriptions", icon: ICONS.subs },
];
const YOU = [
  { href: "/history", label: "History", icon: ICONS.history },
  { href: "/later", label: "Watch later", icon: ICONS.later },
  { href: "/setup", label: "Intentions & channels", icon: ICONS.setup },
];

function NavLink({ href, label, icon, current }: { href: string; label: string; icon: string; current: boolean }) {
  return (
    <Link href={href} className="guide-link" aria-current={current ? "page" : undefined}>
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d={icon} />
      </svg>
      <span>{label}</span>
    </Link>
  );
}

export function GuideView({ pathname }: { pathname?: string }) {
  return (
    <nav className="guide" aria-label="Main">
      {MAIN.map((l) => (
        <NavLink key={l.href} {...l} current={pathname === l.href} />
      ))}
      <hr />
      <h2 className="guide-h">You</h2>
      {YOU.map((l) => (
        <NavLink key={l.href} {...l} current={pathname === l.href} />
      ))}
      {pathname !== undefined && <ChannelList pathname={pathname} />}
    </nav>
  );
}

function ChannelList({ pathname }: { pathname: string }) {
  const settings = useSettings();
  const library = useLibraryData();
  if (!settings.channels.length) return null;
  const avatars = new Map(library?.videos.map((v) => [v.channelId, v.channelThumb]));
  const channels = [...settings.channels].sort((a, b) => a.title.localeCompare(b.title));
  return (
    <>
      <hr />
      <h2 className="guide-h">Channels</h2>
      {channels.map((c) => (
        <Link
          key={c.id}
          href={`/channel/${c.id}`}
          className="guide-link"
          aria-current={pathname === `/channel/${c.id}` ? "page" : undefined}
        >
          <Avatar src={c.thumbnail || avatars.get(c.id)} name={c.title} size={24} />
          <span>{c.title}</span>
        </Link>
      ))}
    </>
  );
}

export default function Guide() {
  return <GuideView pathname={usePathname()} />;
}
