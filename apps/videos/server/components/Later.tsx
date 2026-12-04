"use client";

import { removeLater, useHydrated, useLater, useSettings } from "@/lib/store";
import { targetFor } from "./ui";
import VideoRow from "./VideoRow";

export default function Later() {
  const hydrated = useHydrated();
  const later = useLater();
  const settings = useSettings();
  if (!hydrated) return <main className="narrow" />;
  const now = new Date();
  return (
    <main className="narrow">
      <h1 className="page-title">Watch later</h1>
      {!later.length && (
        <p className="status">Nothing saved. Use the ⋮ menu on any video to save it for later.</p>
      )}
      <div className="list">
        {later.map((v) => (
          <VideoRow
            key={v.id}
            target={targetFor(v, settings)}
            now={now}
            actions={
              <button type="button" className="link-btn" onClick={() => removeLater(v.id)}>
                Remove
              </button>
            }
          />
        ))}
      </div>
    </main>
  );
}
