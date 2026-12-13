import { api, unwrap, type Schemas } from "../api/client";
import { nodeLabel, reasonLabel } from "./labels";
import { ReasonAction } from "./parts";

/** Only the actions the API offers for this task; the state rules stay on the server. */
export function TaskActions({ task, done }: { task: Schemas["Task"]; done: () => void }) {
  const blocker = task.destination_blocker;
  const path = { task_id: task.id };
  const subject = `task ${nodeLabel(task.node_id)}`;
  return (
    <div className="actions">
      {blocker && (
        <p>
          {blocker.code !== task.state_reason_code && `${reasonLabel(blocker.code)}. `}
          {typeof blocker.detail.platform === "string" && `Platform ${blocker.detail.platform}. `}
          {typeof blocker.detail.brand_id === "string" && `Brand ${blocker.detail.brand_id}. `}
          Minta administrator menyiapkan semua tujuan publikasi, lalu muat ulang halaman.
          Jika target keliru, kirim revisi paket dengan tujuan yang benar.
        </p>
      )}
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
