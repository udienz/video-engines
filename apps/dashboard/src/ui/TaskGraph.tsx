import type { Schemas } from "../api/client";
import { age } from "./format";
import { stages } from "./graph";
import { translate } from "./i18n";
import { HOLD_ACTION, nodeLabel, reasonLabel, stateTone } from "./labels";
import { Badge, Code } from "./parts";
import { TaskActions } from "./TaskActions";

const ACTIVE = new Set(["CLAIMED", "RUNNING", "CANCEL_REQUESTED"]);

/**
 * The phase is always shown. A percentage appears only when the worker reported one.
 * Liveness (the heartbeat) is a separate line: progress never proves a worker is alive.
 */
export function Progress({ task, now }: { task: Schemas["Task"]; now: string }) {
  if (!ACTIVE.has(task.state)) return null;
  return (
    <dl className="facts">
      <dt>{translate("Fase")}</dt>
      <dd>{task.phase ?? translate("Belum dilaporkan")}</dd>
      {typeof task.progress_percent === "number" && (
        <>
          <dt>{translate("Progres")}</dt>
          <dd>
            <progress max={100} value={task.progress_percent} aria-label={translate("Progres task")} />{" "}
            {task.progress_percent}%
          </dd>
        </>
      )}
      <dt>{translate("Heartbeat")}</dt>
      <dd>{age(task.last_heartbeat_at, now)}</dd>
    </dl>
  );
}

export function TaskGraph({
  tasks,
  now,
  done,
}: {
  tasks: Schemas["Task"][];
  now: string;
  done: () => void;
}) {
  return (
    // Focusable so a keyboard user can scroll a deep graph.
    <ol className="graph" role="region" tabIndex={0} aria-label={translate("Tahapan task")}>
      {stages(tasks).map((stage, index) => (
        <li key={index}>
          <h3>{translate("Tahap {number}", { number: index + 1 })}</h3>
          <ul>
            {stage.map((task) => (
              <li key={task.id} className={`node ${stateTone(task.state)}`}>
                <h4>
                  <a href={`#/tasks/${task.id}`}>{nodeLabel(task.node_id)}</a>
                </h4>
                <p>
                  <Badge value={task.state} /> <Code>{task.task_type}</Code>
                </p>
                {task.depends_on.length > 0 && (
                  <p>{translate("Setelah {tasks}", { tasks: task.depends_on.map(nodeLabel).join(", ") })}</p>
                )}
                {task.state_reason_code && (
                  <p>
                    {reasonLabel(task.state_reason_code)} <Code>{task.state_reason_code}</Code>
                  </p>
                )}
                {task.state === "HOLD" && <p>{HOLD_ACTION}</p>}
                <Progress task={task} now={now} />
                <TaskActions task={task} done={done} />
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}
