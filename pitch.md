# Sada client pitch

## Opening

Instead of using a chat assistant to open Google Maps or Talabat, paste or fetch a few reviews manually, and ask what customers think, Sada turns review monitoring into a repeatable operational workflow.

A chat interface that can follow links is useful for occasional questions. It cannot reliably collect and maintain thousands of reviews, preserve their source and timestamps, detect changes automatically, or produce repeatable evidence for every answer.

## The limitations of a link-aware chat approach

### Scale

A chat can fetch or summarize a small set of reviews, but each answer depends on whatever pages or context can be retrieved at that moment. It has no stable review history, branch-level time series, or reusable analysis cache. More branches, sources, and reviews require more retrieval and processing, with higher latency and cost.

### Control and repeatability

Live webpages can change, and retrieval rules or permissions can affect what the chat sees. A chat response may mix a general summary with unsupported conclusions, and it may be difficult to reproduce or verify the exact reviews that produced it.

### Cost

Sending reviews and retrieval context repeatedly to a general LLM wastes tokens. The cost grows with the number of reviews, branches, refreshes, and follow-up questions. A chat system also needs extra prompting to enforce formats, evidence, and calculations.

### Privacy and retention

Customer reviews may include names or personal details. Sending live pages or review text to an external service requires clear authorization, data-handling terms, retention limits, access controls, redaction, and logging rules. A link-aware chat does not automatically provide these controls.

### Workflow integration

A chat interface can answer questions, but it does not naturally ingest scheduled exports, deduplicate reviews, enqueue analysis jobs, recompute branch metrics, detect anomalies, alert operators, or produce an approved report. It also cannot guarantee that a new source follows the same schema or that every result is tied to the database and original review IDs.

## How Sada changes the system

Sada collects and stores reviews from sources in a consistent schema. The seed dataset provides a guaranteed demo; later, real collection and owner exports can use source-specific connectors.

- **Scale:** ingestion workers can process reviews in parallel and preserve source, branch, timestamp, text, and external identity.
- **Idempotency:** stable hashes prevent duplicate reviews when jobs or source refreshes are retried.
- **Cost control:** each review is analyzed once or in batches, stored, and reused. Dashboards and investigations do not need to resend every review to an LLM.
- **Repeatability:** branch metrics and aspect results are stored with their model or processing version. An anomaly detector can use deterministic calculations instead of asking an LLM to recalculate trends.
- **Evidence:** every investigation claim can link back to numbers and exact review spans, rather than relying on an untraceable chat summary.
- **Privacy:** the local MVP remains restricted to the demo environment. A deployed version can add authentication, authorization, tenant isolation, reviewer-name hashing, retention policies, encryption, audit logs, and provider data-handling controls.
- **Workflow automation:** ingestion, analysis, metrics, anomaly detection, and investigations can be separate queued stages with retries and dead-letter handling.

## The role of the LLM

The sentiment/ABSA component extracts aspects and polarities from structured review text. The Investigation Agent reasons over stored metrics and evidence, compares periods, branches, and sources, verifies hypotheses, and recommends an action.

The LLM is therefore used at the stages that require language understanding and judgment. It is not used to recalculate all metrics or to replace ingestion, idempotency, databases, queues, and anomaly detection.

## Future scalability and product maturity

The MVP is designed to grow without replacing the core concepts:

- Redis Streams can distribute work across review-ingestion and analysis workers.
- Consumer groups can support retries and reclaim stuck jobs.
- A specialized Arabic sentiment classifier can replace or augment an LLM adapter while preserving the same result contract.
- Embeddings can support semantic review search.
- The dashboard can show branch trends, aspect distributions, alerts, and investigation reports.
- User authentication and business-level permissions can separate clients and data.
- CSV, Google Maps, Talabat, and later connectors can share one ingestion and source model.

## Short client-facing pitch

“Sada does not rely on a chat assistant repeatedly reading public pages and guessing at the answer. It builds a controlled review database, analyzes reviews once into structured evidence, detects branch drops, and uses an agent only for investigation, comparison, verification, and practical recommendations.”
