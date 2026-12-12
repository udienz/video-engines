import { Button } from "@/components/ui/button";
import { contentUrl, type Schemas } from "../../api/client";
import { duration, short } from "../format";
import { Icon } from "../icons";
import { HOLD_ACTION, nodeLabel, reasonLabel, waiting } from "../labels";
import { Code, Panel } from "../parts";
import { TaskActions } from "../TaskActions";

type Review = Schemas["Review"];

function ReviewCard({ review }: { review: Review }) {
  const { artifact } = review;
  const length = duration(review.duration_seconds);
  const approved = review.decisions[0]?.decision === "APPROVED";
  // A Studio Video's output is decided on the Terbit tab of its Studio page.
  const reviewHref = review.studio_video_id
    ? `#/studio/${encodeURIComponent(review.studio_video_id)}?tab=terbit`
    : `#/qc/${artifact.id}`;
  const facts = [
    review.width && review.height ? `${review.width} × ${review.height}` : null,
    artifact.media_type?.split("/")[1]?.toUpperCase() ?? artifact.artifact_type,
  ].filter(Boolean);
  return (
    <div className="attention">
      <div className="thumbnail">
        {artifact.media_type?.startsWith("video/") ? (
          // A still of the file itself; playing happens in the review view.
          <video
            preload="metadata"
            muted
            tabIndex={-1}
            aria-label={`Cuplikan ${review.title}`}
            src={`${contentUrl(artifact.id)}#t=0.5`}
          />
        ) : (
          <Icon name="doc" size={40} />
        )}
        {length && <span>{length}</span>}
      </div>
      <div className="attention-body">
        <span className={`badge ${review.qc_passed ? "busy" : "bad"}`}>
          <Icon name="shield" size={14} /> {review.qc_passed ? "QC lolos" : "QC gagal"}
        </span>
        <h3>{review.title}</h3>
        <p className="muted">{review.package_id ?? `JOB-${short(review.workflow_instance_id)}`}</p>
        <p className="meta">
          <Icon name="frame" size={16} /> {facts.join(" · ")}
          <Icon name="shield" size={16} /> SHA-256 terverifikasi
        </p>
        <p className="muted">
          {review.qc_passed
            ? "Lolos pemeriksaan teknis. Tonton dan putuskan sebelum publikasi."
            : "Pemeriksaan teknis gagal. Perbaiki penyebabnya, lalu produksi ulang."}
        </p>
        <div className="actions">
          <Button asChild className="no-underline">
            <a href={reviewHref}>
              <Icon name="shield" size={16} /> Tinjau QC
            </a>
          </Button>
          <Button asChild variant="outline" className="no-underline">
            <a href={`#/jobs/${review.workflow_instance_id}`}>
              <Icon name="doc" size={16} /> Lihat detail
            </a>
          </Button>
        </div>
      </div>
      <div className="lock">
        <Icon name="lock" size={30} />
        <strong>
          {approved ? "Disetujui, belum diserahkan" : "Publikasi terkunci sampai disetujui"}
        </strong>
        <p>
          {approved
            ? `Serahkan ke publikasi dari ${review.studio_video_id ? "tab Terbit di Studio" : "halaman QC & Approval"}.`
            : "Video ini belum dapat dipublikasikan karena masih dalam tahap QC dan approval."}
        </p>
      </div>
    </div>
  );
}

/** The first output that waits for a decision, else the held tasks with their reasons. */
export function AttentionPanel({
  reviews,
  held,
  done,
}: {
  reviews: Review[];
  held: Schemas["Task"][];
  done: () => void;
}) {
  const queue = reviews.filter(waiting);
  const first = queue[0];
  return (
    <Panel
      icon="warning"
      title="Perlu perhatian"
      note="Job yang memerlukan tindakan: QC, approval, atau HOLD."
      link={
        first && held.length > 0
          ? { href: `#/tasks/${held[0].id}`, label: `Tangani ${held.length} task HOLD` }
          : queue.length > 1
            ? { href: "#/qc", label: `${queue.length - 1} lainnya` }
            : undefined
      }
      className="alerting"
    >
      {first && <ReviewCard review={first} />}
      {/* One thing at a time: while an output waits, held tasks stay one link away. */}
      {!first && held.length > 0 && (
        <ul className="holds">
          {held.map((task) => (
            <li key={task.id}>
              <Icon name="pause" size={22} />
              <div>
                <p>
                  <a href={`#/tasks/${task.id}`}>
                    {nodeLabel(task.node_id)} ({task.workflow_key})
                  </a>
                  : <strong>{reasonLabel(task.state_reason_code)}</strong>
                  {reasonLabel(task.state_reason_code) !== task.state_reason_code && (
                    <>
                      {" "}
                      <Code>{task.state_reason_code}</Code>
                    </>
                  )}
                </p>
                <p className="muted">{HOLD_ACTION}</p>
                <TaskActions task={task} done={done} />
              </div>
            </li>
          ))}
        </ul>
      )}
      {!first && held.length === 0 && (
        <p className="empty">Tidak ada yang perlu ditindak sekarang.</p>
      )}
    </Panel>
  );
}
