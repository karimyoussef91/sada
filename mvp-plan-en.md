# MVP Plan: Multi-Source Arabic Customer Review Analyzer

**Proposed project name:** `Sada` (صدى, "echo"): "What are your customers saying about each branch?"

**The idea in one line:** A platform that collects customer reviews for each branch or product from multiple sources (Google Maps, Talabat, and others), analyzes them with an understanding of Arabic dialects, and includes an **Investigation Agent** that detects a drop in any branch's rating, gathers evidence across all sources, identifies the main cause, compares with other branches and competitors, and then recommends a practical action.

**Goal of the project:** A single portfolio item on Mostaql that proves three skills at once:
1. **Real Agentic AI** (an agent that plans, runs tools, and verifies), not an ordinary chatbot.
2. **Backend + Distributed Systems** (parallel ingestion through a queue, idempotency, retries).
3. **Understanding of the Arab market** (dialects, sarcasm, Franco-Arabic), a selling point most competitors lack.

---

## 1. Scope

### In the MVP
| Component | Details |
|---|---|
| **Sources** | Google Maps (real, via API or a collection tool) + Talabat (simple scraping, demo only) + a **seeded dataset** as a guaranteed fallback |
| **Entities** | One main brand (e.g. a restaurant chain) with 4 to 6 branches + one or two competitors |
| **Analysis** | Aspect-Based Sentiment for each review: aspects (taste, price, delivery, cleanliness, service, waiting time) + polarity + dialect + sarcasm flag |
| **Language** | Modern Standard Arabic, Egyptian, Gulf, Franco-Arabic (Arabizi), and mixed Arabic/English |
| **Free-form queries** | Questions in Arabic such as: "Why is the Maadi branch dropping this month?" or "Compare delivery across the Cairo branches" |
| **Investigation Agent** | The core feature: detect a drop, gather evidence, identify the cause, compare, recommend |
| **Dashboard** | Each branch's rating over time, aspect distribution, drop alerts, investigation report |
| **Running it** | `docker compose up` runs everything locally with sample data |

### Out of the MVP (listed in the README as a Roadmap)
- X and Facebook (API cost or closure).
- Noon, Amazon, and YouTube comments (phase 2: the connector interface is ready for them).
- User accounts, multi-tenancy, payments.
- Automatic replies to reviews.
- Fine-tuning a custom model (we rely on an LLM + a good prompt + an optional lightweight classifier).
- Deployment on Kubernetes (Docker Compose is enough; we note that the design is ready to scale).

---

## 2. Architecture

```
                 ┌──────────────────────────────────────────┐
                 │            UI (Streamlit)                │
                 │ Dashboard │ Ask (free query) │ Investigate│
                 └──────────────────┬───────────────────────┘
                                    │ REST / SSE (streaming)
                 ┌──────────────────▼───────────────────────┐
                 │            FastAPI (API Gateway)          │
                 │ /sources /ingest /branches /ask /investigate
                 └───────┬──────────────────────┬───────────┘
                         │ enqueue jobs          │ run agent
          ┌──────────────▼─────────┐   ┌─────────▼──────────────┐
          │   Queue (Redis Streams) │   │  Agent Service          │
          │  ingest.* / analyze.*   │   │  (LangGraph)            │
          └──────┬───────────┬──────┘   │  tools → DB / vectors   │
                 │           │          └─────────┬──────────────┘
     ┌───────────▼──┐  ┌─────▼────────────┐       │
     │ Ingest Workers│  │ Analysis Workers │       │
     │ (per source,  │  │ (batch LLM ABSA, │       │
     │  rate-limited)│  │  embeddings)     │       │
     └───────┬───────┘  └─────┬────────────┘       │
             └────────┬───────┘                    │
                 ┌────▼────────────────────────────▼──┐
                 │ PostgreSQL + pgvector               │
                 │ reviews, aspects, branches, metrics,│
                 │ anomalies, investigations           │
                 └─────────────────────────────────────┘
```

### Data flow
1. **Ingest:** The user (or a scheduler) requests a source refresh for a branch ← FastAPI puts a job on `ingest.<source>` ← a source-specific worker fetches the reviews with rate limiting and retries ← writes them to `reviews_raw` with a `content_hash` (idempotent: no duplicates).
2. **Analyze:** Each new review produces a job on `analyze` ← workers group reviews into batches (e.g. 20 reviews per LLM call to cut cost) ← output structured JSON (aspects, polarity, dialect, sarcasm, supporting quote) + an embedding.
3. **Metrics:** A periodic job computes, for each branch × week × aspect: average rating, negative ratio, volume.
4. **Detect:** A simple, explainable anomaly detector (rolling mean + z-score, or the last 14 days compared with the previous 60) ← records an `anomaly` and triggers the Investigation Agent automatically.
5. **Investigate / Ask:** The agent works on the analyzed data through defined tools and streams its steps to the UI (SSE) so the client can see the agent's "thinking".

### Why this design highlights distributed-systems expertise
- **Queue + consumer groups** (Redis Streams): horizontally scalable workers, `XACK` and reclaiming of stuck jobs (at-least-once + idempotent writes = effectively exactly-once).
- **Backpressure and per-source rate limiting** (a token bucket in Redis) so we are not blocked by the source and do not exceed LLM limits.
- **Dead-letter queue** for reviews whose analysis failed.
- **A small benchmark in the README:** time to analyze 10,000 reviews with one worker versus 8 workers (one convincing number beats a page of explanation).

---

## 3. Tech Stack

| Layer | Choice | Reason |
|---|---|---|
| API | **FastAPI** + Pydantic v2 | Fast, async, automatic OpenAPI docs that show well in the video |
| Agent | **LangGraph** | Explicit control over state, steps, and branching, the best fit for a multi-stage investigation agent. (CrewAI is easier but gives less control and is less convincing coming from an engineer) |
| Queue | **Redis Streams** | Lightweight, enough for the MVP, supports consumer groups. (Alternative in the README: Kafka/RabbitMQ when scaling) |
| Workers | Python asyncio workers (or Celery/Arq) | `arq` or hand-written workers on Redis Streams to show understanding instead of hiding it behind a framework |
| DB | **PostgreSQL + pgvector** | One database for structured data and embeddings, which simplifies operations |
| LLM | A strong model via API (Claude or GPT) for analysis and the agent, behind a swappable `LLMProvider` layer | High quality on dialects. Prefer a cheaper model for batch ABSA and a stronger model for the agent |
| Embeddings | A multilingual model (such as `multilingual-e5` or `bge-m3`) | Good Arabic support, runs locally |
| Arabic baseline (optional) | MARBERT or CAMeLBERT for fast classification | An "LLM vs. specialized Arabic model" comparison adds research depth that suits the PhD |
| UI | **Streamlit** | The fastest route to a good-looking dashboard in Python; Next.js is deferred to a later version |
| Charts | Plotly | Interactive, with acceptable RTL support |
| Running | Docker Compose + Makefile | `make demo` runs everything and loads the data |
| Quality | pytest, ruff, GitHub Actions | A green CI badge on the repo = client confidence |
| Observability | Langfuse or LangSmith (optional) + structured logs | To show traces of the agent's steps |

> **Note:** Check the pricing and limits of the APIs (LLM, Google Places) at build time, since they change.

---

## 4. Data Strategy

### 4.1 Google Maps
- The **official Google Places API** returns a limited number of reviews per place (around 5), which is not enough for time-based analysis.
- **For the demo:** use a paid collection service with free credit (such as Outscraper or SerpAPI) to pull a few hundred reviews per branch once, and save them as a snapshot.
- **In a real product:** the Google Business Profile API (requires the client to own the business), which is the full official route.

### 4.2 Talabat
- There is no public review API. For the demo: a simple scraper (Playwright) at a low rate, for a few restaurants only, respecting the terms.
- **In a real product:** the owner's export (CSV/Excel) from the merchant dashboard, so also build a **CSV connector**; this convinces the client that the solution is legally workable.

### 4.3 Seeded dataset (the guaranteed fallback) ⭐
This is the backbone of the demo, because real data may not contain a clear "story".
- A fictional restaurant chain (e.g. "Burger El-Hara") with 5 branches in Cairo and Riyadh + one competitor.
- **~3,000 reviews over 6 months**, generated by an LLM with variety: Egyptian, Gulf, MSA, Franco-Arabic, sarcasm ("الأكل وصل سخن جداً... بعد ساعتين 👏", "The food arrived very hot... after two hours 👏"), emoji, spelling mistakes.
- **Planted incidents** that the agent uncovers in the video:
  1. Maadi branch: a sharp drop in week 18 caused by **delivery delays** after a change of delivery company (shows up on Talabat more than on Google).
  2. Olaya branch (Riyadh): a gradual decline in **taste** after a supplier change, while the nearby competitor stays stable.
  3. Noise with no story in another branch (to test that the agent does not invent causes).
- Saved in `data/seed/` with a reproducible generation script (fixed seed), and clearly labeled as sample data.
- **Ground truth:** a file listing the planted causes, used to evaluate the agent automatically (eval).

### 4.4 Data schema (short)
```
brands(id, name, is_competitor)
branches(id, brand_id, name, city, lat, lng)
sources(id, kind)                       -- google_maps, talabat, csv, seed
reviews(id, branch_id, source_id, external_id, author_hash,
        rating, text, lang_detected, created_at, content_hash UNIQUE)
review_analysis(review_id, dialect, is_sarcastic, overall_sentiment,
                summary_ar, embedding vector)
review_aspects(review_id, aspect, polarity, intensity, evidence_span)
branch_metrics(branch_id, period_start, aspect, avg_rating,
               neg_ratio, volume)
anomalies(id, branch_id, metric, window, z_score, detected_at, status)
investigations(id, anomaly_id, query, steps_json, report_md, created_at)
```

---

## 5. Agent Design

### 5.1 Tools available to the agent
| Tool | Purpose |
|---|---|
| `get_branch_trend(branch, metric, period)` | Time series of the rating or of a specific aspect |
| `find_change_point(branch)` | When exactly the drop started |
| `aspect_breakdown(branch, before, after)` | Which aspects changed between the two periods (the delta) |
| `search_reviews(branch, query, period, source)` | Semantic search (pgvector) + filtering, returns quotes |
| `compare_branches(aspect, period, branches)` | Comparison with the other branches |
| `compare_competitor(branch, radius_km)` | Comparison with a nearby competitor over the same period |
| `source_split(branch, period)` | Is the problem in one source (delivery via Talabat) or general |
| `run_sql(query)` (read-only, with an allow-list) | For unexpected free-form questions |

### 5.2 LangGraph flow for the Investigation Agent
```
[Detect / user query]
        │
        ▼
  Scope ─────────► determine the branch, period, metric
        │
        ▼
  Quantify ──────► change point + size of the drop + aspect deltas
        │
        ▼
  Hypothesize ───► 2-3 ranked hypotheses (e.g. delivery, taste)
        │
        ▼
  Gather Evidence (parallel fan-out per hypothesis)
     ├─ search_reviews  ├─ source_split  └─ compare_branches/competitor
        │
        ▼
  Verify / Critic ───► Is the evidence sufficient? Do the quotes really support the hypothesis?
        │   └── no ← back to Gather (at most 2 rounds)
        ▼
  Recommend ─────► a practical action + a follow-up KPI + a confidence score
        │
        ▼
  Report (Arabic Markdown + numbers + 3-5 quotes with their sources)
```

### 5.3 Principles that make the agent convincing
- **Every claim is tied to evidence:** each cause in the report comes with numbers and quotes linking to the original review.
- **A Critic node:** prevents hallucination and shows engineering maturity.
- **Parallel fan-out for evidence** (another signal of parallelism expertise).
- **Streaming the steps** to the UI: the client sees "Searching Talabat reviews... Comparing with the Nasr City branch...".
- **Clear limits:** max steps, a timeout, and a token budget per investigation.

### 5.4 Example report output
> **Maadi branch: down 0.8 stars (4.3 → 3.5) since October 12**
> **Main cause (high confidence):** delivery delays. Delivery complaints rose from 8% to 41%, 87% of them from Talabat, while the taste rating is stable.
> **Comparison:** the other Cairo branches were not affected; the nearby competitor is stable.
> **Evidence:** "الأوردر وصل بعد ساعة ونص والبطاطس باردة" ("The order arrived after an hour and a half and the fries were cold") (Talabat, October 15)...
> **Recommendation:** review the new delivery company agreement for this branch, and track "delivery complaint rate" weekly with a target below 15%.

### 5.5 Evaluation (Evals)
- **ABSA:** 200 hand-labeled reviews (varied dialects) ← accuracy / F1 for aspects and polarity, with a per-dialect table. Optionally compare the LLM with MARBERT.
- **The agent:** did it find the planted cause in all three cases? And did it refrain from inventing a cause in the noise case?
- Results go in the README as a table; this is a strong differentiator, because most portfolio projects have no evaluation.

---

## 6. Milestones: solo developer, about 5 weeks

| Week | Deliverable | Definition of "done" |
|---|---|---|
| **1: Foundation and data** | Repo structure, Docker Compose (API + Postgres + Redis), schema and migrations, the seed dataset generation script with the planted stories | `make demo` loads 3,000 reviews into the database |
| **2: Ingestion + analysis** | Redis Streams + ingest and analysis workers, LLM ABSA with batching and structured output, embeddings, DLQ, idempotency. One real connector (Google Maps) + CSV | All reviews analyzed; benchmark of one worker vs. N workers |
| **3: Metrics and the agent** | branch_metrics, the anomaly detector, the agent's tools, full LangGraph flow with the Critic | The agent uncovers the three stories from the command line |
| **4: UI and free-form queries** | Streamlit: branches dashboard, "Ask" page, investigation page with streamed steps, downloadable report | The demo scenario runs end to end in the UI |
| **5: Quality and presentation** | Evals and the results table, tests, CI, README in Arabic and English, architecture diagram, GIF, one-minute video, (optional) Talabat scraper | The repo is ready to publish on Mostaql |

**Cut rule if time runs short:** drop, in this order: Talabat scraper ← MARBERT baseline ← Langfuse ← compare_competitor. **Do not drop** the seed dataset, the agent, or the queue.

**Quick version (two weeks) if you need something to show fast:** seed data only + synchronous analysis + an agent without the Critic + Streamlit, then add the queue and the real sources later as v2 (the updates on GitHub themselves serve as proof of activity).

---

## 7. Proposed repo structure
```
sada/
├── api/            # FastAPI routers, schemas
├── workers/        # ingest_worker.py, analyze_worker.py, metrics_job.py
├── connectors/     # base.py, google_maps.py, talabat.py, csv_import.py
├── analysis/       # absa.py, prompts/, embeddings.py, dialect.py
├── agent/          # graph.py, tools.py, prompts/, report.py
├── detection/      # anomaly.py
├── ui/             # streamlit_app.py, pages/
├── data/seed/      # generate.py, ground_truth.yaml
├── evals/          # absa_eval.py, agent_eval.py, labeled_200.jsonl
├── infra/          # docker-compose.yml, Dockerfiles
├── tests/
├── docs/           # architecture.png, demo.gif
└── README.md       # Arabic + English
```

---

## 8. Presenting it on Mostaql

### 8.1 GitHub
- **The README opens with the value, not the technology:** one line + a GIF of the Investigation Agent at work + a "run it in 3 commands" section.
- Sections: Problem ← Solution ← Architecture (diagram) ← Results (evals table + benchmark) ← Running it ← Roadmap.
- Green CI badges, MIT license, a clear notice that the data is sample data and that the scraping is for demo only.

### 8.2 The one-minute video (suggested script)
| Seconds | Scene |
|---|---|
| 0-8 | The problem: "You have 5 branches and hundreds of reviews in different dialects across several platforms. Which branch is slipping? And why?" |
| 8-20 | The dashboard: branch ratings, a red alert on the Maadi branch |
| 20-42 | Click "Investigate": the agent's steps appear live ← the report: cause, comparison, quotes, recommendation |
| 42-52 | A free-form question in Egyptian Arabic: "What do people complain about most in Riyadh?" ← instant answer |
| 52-60 | A quick shot of the architecture (parallel workers) + "Available to customize for your business" + your name |

Clear Arabic voice-over, written subtitles, no loud music. Record with OBS or Loom.

### 8.3 The Mostaql portfolio item
- **Title:** "An AI system that analyzes Arabic customer reviews and finds why branch ratings drop"
- **Description (for the client, not the programmer):** what it solves; supported sources; understanding of dialects and sarcasm; the Investigation Agent; customizable for restaurants, pharmacies, stores, clinics.
- **Images:** the cover image = the investigation report in Arabic (stronger than a dashboard screenshot), then the dashboard, then the architecture.
- **Tags:** Python, FastAPI, AI Agents, LangGraph, NLP, Data Analysis, Arabic NLP.
- Links to GitHub and the video.

### 8.4 Reusing it in proposals
- Derived services you can offer directly: "A review analysis dashboard for your business", "An AI agent that answers questions about your data", "A parallel, scalable data collection system".
- In every proposal for an NLP or Agents project: one sentence + the video link.
- A later Khamsat service idea: "A Google Maps review analysis report for your business" at a fixed price (it brings in clients for the full version).

---

## 9. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Scraping gets blocked or Talabat pages change | The seed dataset is the main demo source; a saved snapshot; the CSV connector |
| LLM cost | Batching, a cheaper model for ABSA, caching by content_hash, analyzing the seed once and saving the results |
| Agent hallucination | Data-only tools, the Critic, mandatory quotes, the "no story" eval case |
| Weak understanding of a particular dialect | A test set per dialect; few-shot examples for each dialect in the prompt |
| Privacy | Encrypt/hash reviewer names, do not publish real personal data in the repo |
| Scope creep | Stick to the cut rule in section 6 |

---

## 10. Immediate next steps
1. Choose the name and the business type for the sample data (restaurants are the clearest for a demo).
2. Create the repo, the structure, and Docker Compose (day one).
3. Write the seed dataset generation script with the three planted stories (because it unlocks everything after it).
