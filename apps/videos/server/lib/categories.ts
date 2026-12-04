import type { Category } from "./types";

export const CATEGORY_META: Record<
  Category,
  { label: string; color: string; tint: string }
> = {
  ent: { label: "Entertainment", color: "#B4491A", tint: "#F3DED2" },
  int: { label: "Interests", color: "#256B5D", tint: "#D5E8E2" },
  edu: { label: "Education", color: "#2F4FC4", tint: "#DCE2F7" },
};

/**
 * YouTube's own video categories, mapped to ours.
 * https://developers.google.com/youtube/v3/docs/videoCategories/list
 */
const YT_CATEGORY_MAP: Record<string, Category> = {
  "1": "ent", // Film & Animation
  "10": "ent", // Music
  "20": "ent", // Gaming
  "23": "ent", // Comedy
  "24": "ent", // Entertainment
  "43": "ent", // Shows
  "2": "int", // Autos & Vehicles
  "15": "int", // Pets & Animals
  "17": "int", // Sports
  "19": "int", // Travel & Events
  "22": "int", // People & Blogs
  "26": "int", // Howto & Style
  "25": "edu", // News & Politics
  "27": "edu", // Education
  "28": "edu", // Science & Technology
  "29": "edu", // Nonprofits & Activism
};

export function categoryFromYouTube(ytCategoryId: string): Category {
  return YT_CATEGORY_MAP[ytCategoryId] ?? "int";
}
