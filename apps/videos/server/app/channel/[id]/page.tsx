import { Suspense } from "react";
import ChannelPage from "@/components/ChannelPage";

async function Channel({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <ChannelPage key={id} channelId={id} />;
}

export default function Page(props: PageProps<"/channel/[id]">) {
  return (
    <Suspense fallback={<main className="home" />}>
      <Channel params={props.params} />
    </Suspense>
  );
}
