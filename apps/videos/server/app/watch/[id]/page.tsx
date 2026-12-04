import { Suspense } from "react";
import Player from "@/components/Player";

async function WatchPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <Player key={id} videoId={id} />;
}

export default function Page(props: PageProps<"/watch/[id]">) {
  return (
    <Suspense fallback={<main className="watch" />}>
      <WatchPage params={props.params} />
    </Suspense>
  );
}
