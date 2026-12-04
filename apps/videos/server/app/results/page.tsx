import { Suspense } from "react";
import Results from "@/components/Results";

export const metadata = { title: "Search · mediaOS" };

export default function Page() {
  return (
    <Suspense fallback={<main className="results" />}>
      <Results />
    </Suspense>
  );
}
