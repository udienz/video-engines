# MVP Worker Transport, Dispatch Queues, and Worker Credentials

- Status: Accepted
- Decision date: 2026-12-01
- Scope: How a dispatch signal reaches a local worker, how messages are routed to nodes, and how a worker proves who it is to the Worker Gateway
- Completes: the "Deferred to Milestone 5" list in [MVP Dispatch Agent](mvp-dispatch-agent.md)
- Related: [MVP Job Queue](mvp-job-queue.md), [MVP Worker Runtime](mvp-worker-runtime.md), [MVP Secret Handling](mvp-secret-handling.md)

## Context

The dispatch agent decision fixed the shape (one agent per node, a Dramatiq message is only a wake-up, workers claim through the Worker Gateway) and left four details for Milestone 5. We answered all four on 2026-12-01, taking the recommended option each time.

## Decisions

### 1. Transport between the agent and local workers: workers long-poll the agent

The agent serves a small HTTP API on a node-local Compose network. A worker connects out to it and waits for a signal (`GET /v1/wake`). A worker runs no server and needs no fixed port.

- The agent holds each Dramatiq message until a waiting worker takes it. It acknowledges the message once a worker has received it.
- If no worker is waiting when a message arrives, the agent rejects it (decision 4 of the dispatch agent record). Reconciliation in the Orchestrator re-dispatches the attempt.
- The dispatch message carries the selected worker's ID as a routing hint, so the agent wakes the right worker when a node runs several. The hint grants nothing: the claim is still checked against the assignment at the Gateway.
- Workers prove they belong to the node with a node-local token (a secret file mounted in the agent and in that node's workers). The token grants only the wake-up endpoint; it grants nothing at the Gateway.

Not chosen: Unix sockets on a shared volume (fragile when a worker restarts, needs shared storage between containers) and an HTTP server in every worker (more attack surface, needs a stable address per worker).

### 2. Supervision: the agent only signals

Workers are Compose services with their own restart policy. The agent never starts, stops, or restarts a worker, and its container has no access to the Docker socket. Mounting that socket would be root on the host.

### 3. Queues and Redis access: one queue per node, one Redis account per node

The Orchestrator sends each dispatch message to the queue `ve.dispatch.<node-name>` (the prefix is `VE_EXEC_DISPATCH_QUEUE`) of the node that owns the selected worker. The outbox row records the queue, so a retry publishes to the same place. Each node gets a Redis account whose key and command permissions cover only that node's queue. `make secrets` generates the accounts and their passwords, and the Redis container loads them from an ACL file. Adding a node needs no code change.

Not chosen: one shared queue without ACLs. Any agent could take another node's messages, and one leaked Redis credential would expose every node.

### 4. Worker credentials: enrolled per worker, stored hashed

`ve-worker-gateway enroll --node <node> --name <worker>` creates the worker row and a random token, stores the token's SHA-256 in `worker_credential`, and writes the token to a secret file. Compose runs it automatically for the development worker; `make enroll-worker` does the same for a real one. The Gateway authenticates every request with `Authorization: Bearer <token>`, resolves it to one worker, and rejects revoked tokens. Revoking one worker does not touch the others.

The token is 32 random bytes, so a fast hash is enough. The database never holds a usable token.

Not chosen: tokens derived from one master key (no per-worker revocation) and self-registration with a shared secret (one leaked secret lets anyone register a fake worker).

## Consequences

- A worker needs three things: the Gateway URL and its own token, the agent URL and the node token, and nothing else. It holds no database or Redis credential.
- A stolen worker token can act only as that worker, and only on attempts assigned to it and fenced by generation.
- The agent is stateless apart from messages in flight, so restarting it loses nothing that reconciliation cannot recover.
