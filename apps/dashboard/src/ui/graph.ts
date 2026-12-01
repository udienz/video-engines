import type { Schemas } from "../api/client";

type Task = Schemas["Task"];

/** Tasks grouped by how many dependency steps precede them. The server rejects cycles. */
export function stages(tasks: Task[]): Task[][] {
  const byNode = new Map(tasks.map((task) => [task.node_id, task]));
  const depth = new Map<string, number>();
  const depthOf = (task: Task): number => {
    let known = depth.get(task.node_id);
    if (known === undefined) {
      known = Math.max(
        0,
        ...task.depends_on.map((node) => {
          const before = byNode.get(node);
          return before ? depthOf(before) + 1 : 0;
        }),
      );
      depth.set(task.node_id, known);
    }
    return known;
  };
  const result: Task[][] = [];
  for (const task of tasks) (result[depthOf(task)] ??= []).push(task);
  return result;
}
