import { api, unwrap, type Schemas } from "../api/client";
import { translate } from "./i18n";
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
          {typeof blocker.detail.platform === "string" && translate("Platform {value}. ", { value: blocker.detail.platform })}
          {typeof blocker.detail.brand_id === "string" && translate("Brand {value}. ", { value: blocker.detail.brand_id })}
          {translate("Minta administrator menyiapkan semua tujuan publikasi, lalu muat ulang halaman. Jika target keliru, kirim revisi paket dengan tujuan yang benar.")}
        </p>
      )}
      {task.actions.includes("retry") && (
        <ReasonAction
          label={translate("Ulangi")}
          subject={subject}
          required
          initial={
            task.state_reason_code
              ? translate("Antrekan lagi task {task}. Penyebab sebelumnya: {cause}.", {
                  task: nodeLabel(task.node_id),
                  cause: reasonLabel(task.state_reason_code),
                })
              : translate("Antrekan lagi task {task}.", { task: nodeLabel(task.node_id) })
          }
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
          label={translate("Batalkan")}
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
