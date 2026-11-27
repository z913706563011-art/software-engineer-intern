# Mock observations — actual local measurements

Measured at: 2026-11-27T08:47:54.115518+00:00. Python: 3.13.7.
Original mock source SHA-256 values are stored in `mock-observations.json` and were unchanged.

## OCR defaults (actual sample, not configured probabilities)

- Dedicated owned process: PID 34600, port 23034; seed 42.
- Original default settings preserved: failure 0.20, hang 0.10, hang delay 600 seconds.
- Sequential requests: 50 distinct readable image references, then 5 badscan references. No retries.
- Diagnostic client socket timeout: **0.5 seconds**. This is measurement configuration, not the application recommendation.
- Readable denominator: **50**. Actual outcomes: ok **30/50 (60.0%)**, HTTP 500 **12/50 (24.0%)**, hang **8/50 (16.0%)**.
- Unreadable: **5/5**, all HTTP 422 with the mock's reason preserved. These five are excluded from the readable failure-rate denominator.
- Client timeouts: **8**; each matches a `hang` in the mock debug records.
- Readable completed HTTP responses (includes 200 and 500; excludes hangs): p50 **1.819 ms**, p95 **22.306 ms**, n=42.
- Client-observed duration across all 55 requests, including timeout-censored requests: p50 **2.324 ms**, p95 **522.816 ms**. Percentiles use nearest rank. The timeout durations are not the completed service latency; the configured 600-second hangs were not awaited.
- Full raw attempts and responses: `mock-observations.json`; complete service debug list also saved separately as `ocr-debug-requests.json`.

## Application configuration recommendation (no production code changed)

Keep the planned initial values: connect timeout **2 s**, read timeout **3 s**, **3 maximum attempts**, backoff **0.5 s, then 1 s**. The observed successful/non-delayed local responses were far below 3 seconds; waiting 600 seconds for the injected hang is unnecessary. Treat read timeouts as an unknown response and retry with bounded limits; record an exhausted-retry reason. A read timeout alone is not a whole-task deadline. These are initial values justified for the local mock sample, not a production-network latency guarantee.

Do not retry an unchanged unreadable image (HTTP 422) as though it were a transient 500. A measurement of request retries does not establish worker-crash recovery; that needs a separate application-level interruption/restart comparison.

## Account-opening forced lost-response experiment

This is **fault injection**, not a default-rate sample: fail=0, lost=1, lost delay=0.8 s; client timeout=0.2 s. Dedicated PID 9316, port 23115. The mock stayed running between requests.

1. First submission timed out after the service had already recorded one ingestion.
2. A debug read before retry showed exactly one delivery.
3. Retried the exact same file bytes with the same key; HTTP 200 returned `deduplicated: true`, the same delivery ID, and `attempts: 2`.
4. A debug read after retry still showed exactly one delivery. Receipt SHA-256 matched the measured file bytes: `d3a62755b784931ee312ce053e707404d05830f1901ca377ac7cbe131a475a1e`.

Evidence: `onboarding-debug-deliveries.json`, `measurement-export.csv`, and the full first/second request results in `mock-observations.json`. This does not yet demonstrate application-level persistent export-key recovery.

## Cleanup and boundaries

Both processes were created by this script on dynamically allocated ports and were stopped using their owned process handles. The unmodified mocks launch no child processes; terminating each process also terminates its request threads. No existing services, application files, or databases were touched. Cleanup details are recorded in the JSON.
