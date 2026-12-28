Privacy, Security, and Retention
================================

Local access controls
---------------------

The local API has no authentication or business-level access controls. Keep it
on trusted local infrastructure and do not expose it publicly. Do not upload
sensitive data until access controls are in place.

Provider data handling
----------------------

When analysis or investigation synthesis is enabled, review text and review IDs
or gathered review evidence are sent to the configured LLM provider. Confirm
authorization and provider data-handling terms first. Google Maps Place IDs are
sent to SerpApi when collecting reviews. Provider requests may incur charges or
consume quota.

Retention and pseudonymous data
-------------------------------

Imported review text, reviewer HMACs, derived identifiers, analysis results,
evidence spans, and queue records remain in the database until an operator
deletes the relevant data. The MVP has no scheduled expiry or self-service
deletion workflow; retention is effectively indefinite. Define and enforce a
retention period and deletion process before production use. Deleting a database
or backups is also required to remove retained copies.

Generated external IDs, content hashes, and reviewer HMACs are pseudonymous,
not anonymous. Protect the HMAC key. Rotating a stable key requires an explicit
plan for losing reviewer-linkage continuity.

Review content and identifiers
------------------------------

Review text is stored verbatim and is not automatically scrubbed; it may
contain names, contact details, or other personal information. File imports do
not log file contents, reviewer names, or source rows. Raw author names and
unmapped columns are not stored. If an author field is supplied, names are
replaced with HMAC-SHA-256 using ``REVIEWER_HASH_KEY``; rows with an author are
rejected if the key is missing or shorter than 32 bytes.

Rows without an external ID use content, timestamp, and rating for identity.
Identical reviews at the same time may be treated as duplicates, while editing
a review may make it appear new. IDs are scoped to a branch and source;
cross-connector duplicate detection is not implemented. Changed content for an
existing file-import ID is reported as a conflict.

Seeded demo reviews stay offline unless explicitly submitted for analysis.
Newly imported reviews enter a transactional outbox and are picked up by the
Redis Streams worker when a sentiment provider is configured.