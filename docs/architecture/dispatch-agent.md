# Dispatch Agent

- Status: Implemented in Milestone 5
- Code: [`services/dispatch-agent`](../../services/dispatch-agent/README.md)
- Decisions: [MVP Dispatch Agent](../decisions/mvp-dispatch-agent.md), [MVP Worker Transport, Dispatch Queues, and Worker Credentials](../decisions/mvp-worker-transport-and-credentials.md)

Each node runs one dispatch agent. It is the only Dramatiq consumer on the node, it holds the node's Redis account, and it has no authority over tasks: no PostgreSQL credential, no claim, no lease, no result. Its job is to turn a message in the node's queue into a wake-up for one local worker.

## Flow

1. The Orchestrator publishes the [`dispatch-message`](../../packages/contracts/README.md) to `ve.dispatch.<node-name>`. The message names the task, the attempt, and the selected worker.
2. The agent consumes it. A message it cannot parse, or whose `schema_version` it does not know, is refused.
3. A worker long-polls `GET /v1/wake?worker_id=<id>&wait=<seconds>` with the node token. The agent hands the message to the waiting worker named in it (any waiting worker if the message names none) and acknowledges the message. If no such worker asks within `VE_HANDOFF_WAIT_SECONDS`, the agent refuses the message.
4. The worker claims the attempt at the [Worker Gateway](worker-gateway.md). Only that claim authorizes work.

Refusing is safe. An unclaimed attempt expires with its dispatch lease, and reconciliation in the Orchestrator dispatches it again from PostgreSQL ([Task Execution](task-execution.md)). The agent acknowledges both delivered and refused messages, so a refused message does not pile up in a dead-letter queue.

`GET /v1/wake` answers `200` with the message, or `204` when nothing arrived within the wait (the worker simply asks again). The node token is a secret file shared by the agent and the workers of one node. It opens only this endpoint and grants nothing at the Gateway.

## Failure behavior

| Event | Result |
|---|---|
| Agent restarts | Messages published meanwhile stay in Redis and are delivered after it starts. A message delivered but not acknowledged is redelivered |
| Duplicate delivery | The worker's claim is idempotent, so the second wake-up changes nothing |
| Redis down | `/readyz` reports not ready, the consumer retries every two seconds, workers keep getting `204`. Reconciliation covers anything lost |
| Message lost with the broker | Reconciliation dispatches the attempt again |
| No worker asking | The message is refused after the hand-off window and the attempt is dispatched again later |

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `VE_REDIS_URL` | required | The node's own Redis account |
| `VE_QUEUE` | required | The node's queue, `ve.dispatch.<node-name>` |
| `VE_NODE_TOKEN` | required | Token shared with this node's workers |
| `VE_HTTP_PORT` | `8300` | Listener; keep it on the node-local network only |
| `VE_WAKE_MAX_WAIT_SECONDS` | `25` | Longest long-poll |
| `VE_HANDOFF_WAIT_SECONDS` | `10` | How long a message waits for its worker to ask |

Metrics at `/metrics`: `ve_agent_messages_total{outcome}` (`delivered`, `rejected_no_worker`, `rejected_invalid`), `ve_agent_broker_errors_total`, and `ve_agent_waiting_workers`.
