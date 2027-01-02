import { Button } from "@/components/ui/button";
import { contentUrl } from "../../api/client";
import { translate } from "../i18n";

type Props = {
  id: string;
  title: string;
  state: string;
  media_type: string | null;
  artifact_type: string;
};

export function VideoDownload({ id, title, state, media_type, artifact_type }: Props) {
  if (state !== "PROMOTED" || artifact_type !== "media.video" || media_type !== "video/mp4") return null;
  const name = title.normalize("NFC").replace(/[^\p{L}\p{N}\p{M}]+/gu, "-").slice(0, 60).replace(/^-|-$/g, "");
  return (
    <Button asChild variant="outline">
      <a href={contentUrl(id)} download={`${name || "video"}-${id.slice(0, 8)}.mp4`}>
        {translate("Unduh MP4")}
      </a>
    </Button>
  );
}
