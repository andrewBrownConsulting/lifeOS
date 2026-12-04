"use client";

import { CATEGORY_META } from "@/lib/categories";
import { followChannel, muteChannel, unmuteChannel, useSettings } from "@/lib/store";
import type { Target } from "@/lib/actions";
import type { HistoryEntry } from "@/lib/types";

/**
 * After a "Something new" video: offer to keep the channel if it was worth
 * it, and say so when a channel has been muted.
 */
export default function DiscoveryFollowUp({
  item,
  entry,
}: {
  item: Target;
  entry?: HistoryEntry;
}) {
  const settings = useSettings();
  if (!item.discovery || entry?.status !== "watched" || !entry.worth) return null;

  const { channelId, channelTitle } = item.video;
  const followed = settings.channels.some((c) => c.id === channelId);
  const muted = settings.mutedChannels.some((m) => m.id === channelId);

  if (followed) {
    return (
      <p className="status" role="status">
        {channelTitle} is now one of your channels.
      </p>
    );
  }
  if (muted) {
    return (
      <div className="actions" role="status">
        <span className="status">Muted {channelTitle}. You won&apos;t see it again.</span>
        <button type="button" className="link-btn" onClick={() => unmuteChannel(channelId)}>
          Undo
        </button>
      </div>
    );
  }
  if (entry.worth === "yes") {
    return (
      <div className="actions">
        <button
          type="button"
          className="btn btn-primary"
          onClick={() =>
            followChannel({ id: channelId, title: channelTitle, thumbnail: "", category: item.category })
          }
        >
          Keep {channelTitle}
        </button>
        <span className="small">
          Adds it to your channels as {CATEGORY_META[item.category].label.toLowerCase()}.
        </span>
      </div>
    );
  }
  if (entry.worth === "no") {
    return (
      <div className="actions">
        <button type="button" className="btn" onClick={() => muteChannel(channelId, channelTitle)}>
          Don&apos;t show {channelTitle} again
        </button>
      </div>
    );
  }
  return null;
}
