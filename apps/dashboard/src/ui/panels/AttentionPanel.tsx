import { Button } from "@/components/ui/button";
import { contentUrl, type Schemas } from "../../api/client";
import { duration, short } from "../format";
import { translate } from "../i18n";
import { Icon } from "../icons";
import { HOLD_ACTION, nodeLabel, reasonLabel, waiting } from "../labels";
import { Code, Panel } from "../parts";
import { TaskActions } from "../TaskActions";
import { kindLabel } from "../studioLabels";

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
            aria-label={translate("Cuplikan {title}", { title: review.title })}
            src={`${contentUrl(artifact.id)}#t=0.5`}
          />
        ) : (
          <Icon name="doc" size={40} />
        )}
        {length && <span>{length}</span>}
      </div>
      <div className="attention-body">
        <span className={`badge ${review.qc_passed ? "busy" : "bad"}`}>
          <Icon name="shield" size={14} /> {review.qc_passed ? translate("QC lolos") : translate("QC gagal")}
        </span>
        <h3>{review.title}</h3>
        <p className="muted">{review.package_id ?? `JOB-${short(review.workflow_instance_id)}`}</p>
        <p className="meta">
          <Icon name="frame" size={16} /> {facts.join(" · ")}
          <Icon name="shield" size={16} /> {translate("SHA-256 terverifikasi")}
        </p>
        <p className="muted">
          {review.qc_passed
            ? translate("Lolos pemeriksaan teknis. Tonton dan putuskan sebelum publikasi.")
            : translate("Pemeriksaan teknis gagal. Perbaiki penyebabnya, lalu produksi ulang.")}
        </p>
        <div className="actions">
          <Button asChild className="no-underline">
            <a href={reviewHref}>
              <Icon name="shield" size={16} /> {translate("Tinjau QC")}
            </a>
          </Button>
          <Button asChild variant="outline" className="no-underline">
            <a href={`#/jobs/${review.workflow_instance_id}`}>
              <Icon name="doc" size={16} /> {translate("Lihat detail")}
            </a>
          </Button>
        </div>
      </div>
      <div className="lock">
        <Icon name="lock" size={30} />
        <strong>
          {approved ? translate("Disetujui, belum diserahkan") : translate("Publikasi terkunci sampai disetujui")}
        </strong>
        <p>
          {approved
            ? translate("Serahkan ke publikasi dari {place}.", {
                place: review.studio_video_id
                  ? translate("tab Terbitkan di Studio")
                  : translate("halaman QC & Approval"),
              })
            : translate("Video ini belum dapat dipublikasikan karena masih dalam tahap QC dan approval.")}
        </p>
      </div>
    </div>
  );
}

/** The first output that waits for a decision, else the held tasks with their reasons. */
export function AttentionPanel({
  reviews,
  held,
  studioHeld,
  done,
}: {
  reviews: Review[];
  held: Schemas["Task"][];
  /** Studio tasks on hold; they have no engine job, so they link to Studio. */
  studioHeld: Schemas["StudioHeldTaskRow"][];
  done: () => void;
}) {
  const queue = reviews.filter(waiting);
  const first = queue[0];
  return (
    <Panel
      icon="warning"
      title={translate("Perlu perhatian")}
      note={translate("Job yang perlu tindakan Anda: pemeriksaan mutu, persetujuan, atau tertahan.")}
      link={
        first && held.length > 0
          ? { href: `#/tasks/${held[0].id}`, label: translate("Tangani {count} task tertahan", { count: held.length }) }
          : queue.length > 1
            ? { href: "#/qc", label: translate("{count} lainnya", { count: queue.length - 1 }) }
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
      {studioHeld.length > 0 && (
        <ul className="holds">
          {studioHeld.map((task) => (
            <li key={task.task_id}>
              <Icon name="pause" size={22} />
              <div>
                <p>
                  <a href={task.video_id ? `#/studio/${encodeURIComponent(task.video_id)}` : "#/studio?tab=tertahan"}>
                    {translate("Studio: {kind}", { kind: kindLabel(task.kind) })}
                    {task.video_id ? ` (${task.video_id})` : ""}
                  </a>
                </p>
                <p className="muted">{task.hold_reason?.trim() || translate("Penyebab tidak tercatat.")}</p>
              </div>
            </li>
          ))}
        </ul>
      )}
      {(held.length > 0 || studioHeld.length > 0) && (
        <p className="muted">
          {translate("Perlu bantuan orang lain?")}{" "}
          <a href="#/pengaturan/lanjutan">{translate("Buat laporan masalah")}</a>
        </p>
      )}
      {!first && held.length === 0 && studioHeld.length === 0 && (
        <p className="empty">{translate("Tidak ada yang perlu ditindak sekarang.")}</p>
      )}
    </Panel>
  );
}
