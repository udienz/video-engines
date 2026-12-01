import { api, unwrap, type Schemas } from "../api/client";
import { nodeLabel } from "./labels";
import { ReasonAction } from "./parts";

/** Only the actions the API offers for this task; the state rules stay on the server. */
export function TaskActions({ task, done }: { task: Schemas["Task"]; done: () => void }) {
  const path = { task_id: task.id };
  const subject = `task ${nodeLabel(task.node_id)}`;
  return (
    <div className="actions">
      {task.actions.includes("retry") && (
        <ReasonAction
          label="Ulangi"
          subject={subject}
          required
          done={done}
          run={(reason) =>
            unwrap(
              api.POST("/v1/owner/tasks/{task_id}/retry", { params: { path }, body: { reason } }),
            )
          }
        />
      )}
      {task.actions.includes("cancel") && (
        <ReasonAction
          label="Batalkan"
          subject={subject}
          required={false}
          done={done}
          run={(reason) =>
            unwrap(
              api.POST("/v1/owner/tasks/{task_id}/cancel", {
                params: { path },
                body: { reason: reason || null },
              }),
            )
          }
        />
      )}
    </div>
  );
}
