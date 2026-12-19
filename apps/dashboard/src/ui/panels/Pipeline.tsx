import { useCallback } from "react";
import { api, unwrap, type Schemas } from "../../api/client";
import { stages } from "../graph";
import { useResource } from "../hooks";
import { translate } from "../i18n";
import { Icon } from "../icons";
import { jobRef, nodeLabel, stateLabel, stateTone, type Tone } from "../labels";
import { Loaded, Panel } from "../parts";

type Step = { key: string; label: string; status: string; tone: Tone };

const ICONS: Record<Tone, string> = {
  good: "check",
  busy: "shield",
  warn: "pause",
  bad: "warning",
  plain: "ring",
};

/** How the approval of a production stands, from its reviews. */
function approvalStep(job: Schemas["InstanceSummary"], reviews: Schemas["Review"][]): Step {
  const mine = reviews.filter((review) => review.workflow_instance_id === job.id);
  const step = { key: "approval", label: "Approval" };
  if (mine.some((r) => r.publications.length > 0)) {
    return { ...step, status: translate("Diserahkan"), tone: "good" };
  }
  const decision = mine.flatMap((r) => r.decisions)[0]?.decision;
  if (decision === "APPROVED") return { ...step, status: translate("Disetujui"), tone: "good" };
  if (decision === "REJECTED") return { ...step, status: translate("Ditolak"), tone: "bad" };
  return { ...step, status: translate("Menunggu"), tone: "plain" };
}

function steps(
  job: Schemas["InstanceSummary"],
  tasks: Schemas["Task"][],
  reviews: Schemas["Review"][],
): Step[] {
  const result: Step[] = stages(tasks)
    .flat()
    .map((task) => ({
      key: task.id,
      label: nodeLabel(task.node_id),
      status: task.state === "RUNNING" ? translate("Berlangsung") : stateLabel(task.state),
      tone: stateTone(task.state),
    }));
  if (job.package_id) {
    result.unshift({ key: "intake", label: "Intake", status: translate("Selesai"), tone: "good" });
  }
  if (tasks.some((task) => task.task_type === "media.qc")) {
    result.push(approvalStep(job, reviews));
  }
  return result;
}

export function Pipeline({
  job,
  reviews,
}: {
  job: Schemas["InstanceSummary"];
  reviews: Schemas["Review"][];
}) {
  const detail = useResource(
    useCallback(
      () =>
        unwrap(
          api.GET("/v1/owner/instances/{instance_id}", {
            params: { path: { instance_id: job.id } },
          }),
        ),
      [job.id],
    ),
  );
  return (
    <Panel
      icon="graph"
      title="Task Pipeline"
      note={`${jobRef(job)}: ${job.title}`}
      link={{ href: `#/graph/${job.id}`, label: translate("Lihat Task Graph") }}
    >
      <Loaded resource={detail} what={translate("pipeline")}>
        {({ tasks }) => (
          // Focusable so a keyboard user can scroll a long pipeline.
          <ol className="pipeline" tabIndex={0} aria-label={translate("Pipeline task")}>
            {steps(job, tasks, reviews).map((step) => (
              <li key={step.key} className={step.tone}>
                <span className="step">
                  <Icon name={ICONS[step.tone]} size={16} />
                  {step.label}
                </span>
                <span className="step-status">{step.status}</span>
              </li>
            ))}
          </ol>
        )}
      </Loaded>
    </Panel>
  );
}
