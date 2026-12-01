# Dispatch Agent

The only Dramatiq consumer on a node (`ve_dispatch_agent`). It turns a message in the node's queue into a wake-up for one local worker and holds no task authority.

Flow, failure behavior, and configuration: [Dispatch Agent](../../docs/architecture/dispatch-agent.md).

| Module | Holds |
|---|---|
| `consumer.py` | The Dramatiq consume loop: parse, offer, acknowledge, reconnect |
| `rendezvous.py` | Where a message meets the worker it names |
| `app.py` | `/v1/wake` long-poll, node token check, health and metrics |
| `config.py` | `VE_*` settings |

Port 8300, node-local network only.
