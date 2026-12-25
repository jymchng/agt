# agt MPMC Broker

The broker runs inside the runtime daemon and is reachable by every
authenticated client over the same socket. It is deliberately **local**:
Unix Domain Sockets, no network, no cluster (PRD Non-Goals).

## Concepts

| Concept | Meaning |
| --- | --- |
| Queue | Named FIFO with capacity, visibility timeout and retry budget. Durable queues persist in SQLite; ephemeral queues live in memory. |
| Consumer | A `(connection, consumer_tag, queue)` subscription. Multiple consumers on one queue **compete**; delivery is round-robin, one copy per message. |
| Topic | Pattern subscription (`agent.*`, exact names, `*` for broadcast). Fan-out copies to every matching subscription; ephemeral by design. |
| Delivery | `broker.deliver` push frame: `{delivery_id, queue, consumer_tag, message}`. |

## Delivery patterns (PRD 6.1)

- **Point-to-point**: publish to a queue consumed by one subscriber —
  agent inboxes (`agent:<agent_id>`) use exactly this.
- **Competing consumers**: N consumers on one queue; each message is
  handled by exactly one of them.
- **Publish/subscribe**: topic patterns; every matching subscription gets a
  copy.
- **Broadcast**: publish with `topic: "*"` — delivered to all topic
  subscribers.
- **Request/response**: correlate with `correlation_id`; reply by publishing
  to a reply queue (`reply:<correlation_id>` is the documented convention).
- **Direct agent communication**: `agent.message`; the runtime publishes to the
  other agent's inbox, appends to the conversation and emits `agent.message`.
  An agent may not publish to an inbox itself.

## Guarantees

- **At-least-once** for durable queue messages. Messages persist until
  acked, expired (`expire_seconds`) or dead-lettered. Recovery after daemon
  restart is automatic.
- **Duplicates are possible** (crash between handling and ack, visibility
  timeout expiry, reconnect redelivery). Consumers **must** deduplicate by
  `message_id` when it matters. Durable publishes are deduplicated by
  `(message_id, queue)`.
- **Exactly-once is not provided and not claimed.**

## Acknowledgement lifecycle

```
pending ──deliver──▶ inflight ──ack──▶ (deleted)
   ▲                    │
   │   nack(requeue)    │ visibility timeout / consumer disconnect
   │   retries+1        ▼
   └────────────── release ──retries > max──▶ <queue>.dlq (durable)
```

- `broker.ack` — success; message removed.
- `broker.nack {requeue: true}` — redeliver (counts as an attempt).
- `broker.nack {requeue: false}` or `broker.reject` — dead-letter
  immediately.
- Visibility timeout (`default_visibility_timeout`) requeues unacked
  inflight messages (counts as an attempt). Consumer **disconnect**
  redelivers without counting against the retry budget.
- When `retries > max_retries`, the message moves to `<queue>.dlq` with
  `{original_queue, message_id, payload, retries, reason}`.

## Backpressure

Queues have `capacity`. On publish:

- policy `reject` (default): `BROKER_QUEUE_FULL` error frame;
- policy `wait`: the publish blocks server-side until space frees or
  `wait_timeout` elapses.

Request handlers run concurrently per connection, so a waiting publish
never blocks the same client's other requests. Slow consumers are protected
in two ways: control frames are bounded (overflow closes the connection)
and event/broker-message pushes drop the oldest entry.

## Inspecting

- `broker.status` — counters (published, delivered, acked, redelivered,
  dead_lettered), queue/consumer/inflight counts.
- `broker.queues` — queue snapshots (durable, capacity, pending depth).
- `broker.inspect {queue}` — one queue's detail.
- `broker.drain {queue}` — drop all pending messages; returns the count.

## CLI mapping

`agt broker status` → `broker.status`; `agt broker queues` →
`broker.queues`. Agent processes may publish to and consume from shared queues
and topics, but not another agent's inbox, and may not inspect or drain
([who may call what](./ipc-protocol.md#who-may-call-what)).
