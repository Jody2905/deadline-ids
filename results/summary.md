# Results

## Throughput: what batching buys

| Detector | One flow at a time | Best with batching | Speed-up | Within a 50 ms deadline | Recall | False positives |
|---|---:|---:|---:|---:|---:|---:|
| Autoencoder | 2,949 flows/s | 296,176 flows/s | 100x | 296,176 flows/s | 77.6% | 4.2% |
| Isolation Forest | 44 flows/s | 45,368 flows/s | 1,041x | 5,212 flows/s | 1.7% | 2.5% |
| Random Forest | 89 flows/s | 71,646 flows/s | 802x | 44,487 flows/s | 99.5% | 0.1% |
| Tiny tree fallback | 4,268 flows/s | 3,264,525 flows/s | 765x | 3,264,525 flows/s | 96.4% | 0.4% |
| zmax fallback | 43,573 flows/s | 733,787 flows/s | 17x | 733,787 flows/s | 0.0% | 0.1% |

## Steady load, 50 ms deadline

Share of flows that missed the deadline / attacks caught on time. Load is relative to the most each detector can handle while still meeting the deadline (batches no longer than 25 ms).

| Detector | Policy | 50% load | 100% load | 200% load |
|---|---|---|---|---|
| Autoencoder | Fixed batches (256 flows / 5 ms) | 0.0% / 77.6% | 91.8% / 6.3% | 98.5% / 1.2% |
| Autoencoder | Deadline-aware batching | 0.0% / 77.6% | 35.9% / 49.8% | 68.0% / 24.7% |
| Autoencoder | Deadline-aware + tree fallback | 0.0% / 77.6% | 4.8% / 77.5% | 37.0% / 54.7% |
| Autoencoder | Deadline-aware + zmax fallback | 0.0% / 77.6% | 19.3% / 31.4% | 46.5% / 0.3% |
| Autoencoder | One flow at a time | 100.0% / 0.0% | 100.0% / 0.0% | 100.0% / 0.0% |
| Isolation Forest | Fixed batches (256 flows / 5 ms) | 0.0% / 1.5% | 0.0% / 1.5% | 96.0% / 0.1% |
| Isolation Forest | Deadline-aware batching | 0.0% / 1.5% | 0.0% / 1.5% | 10.7% / 1.8% |
| Isolation Forest | Deadline-aware + tree fallback | 0.0% / 1.5% | 0.0% / 1.7% | 0.0% / 52.2% |
| Isolation Forest | Deadline-aware + zmax fallback | 0.0% / 1.5% | 0.0% / 1.5% | 0.0% / 0.9% |
| Isolation Forest | One flow at a time | 100.0% / 0.0% | 100.0% / 0.0% | 100.0% / 0.0% |
| Random Forest | Fixed batches (256 flows / 5 ms) | 97.5% / 2.6% | 99.4% / 0.6% | 99.8% / 0.2% |
| Random Forest | Deadline-aware batching | 0.0% / 99.5% | 0.0% / 99.5% | 37.7% / 62.1% |
| Random Forest | Deadline-aware + tree fallback | 0.0% / 99.5% | 0.0% / 99.5% | 0.0% / 97.5% |
| Random Forest | Deadline-aware + zmax fallback | 0.0% / 99.5% | 0.0% / 99.5% | 0.0% / 41.4% |
| Random Forest | One flow at a time | 100.0% / 0.0% | 100.0% / 0.0% | 100.0% / 0.0% |

## Smoke-screen flood: quiet attacks caught on time while the flood is running

| Policy | 0x flood | 1x flood | 2x flood | 4x flood | 8x flood |
|---|---:|---:|---:|---:|---:|
| Fixed batches (256 flows / 5 ms) | 12.3% | 12.8% | 4.1% | 0.2% | 0.1% |
| Deadline-aware batching | 12.3% | 12.8% | 13.0% | 5.7% | 2.9% |
| Deadline-aware + tree fallback | 12.3% | 12.8% | 13.0% | 26.3% | 36.1% |
| Deadline-aware + zmax fallback | 12.3% | 12.8% | 13.0% | 0.0% | 0.0% |
| One flow at a time | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |

## Simulator vs real run (autoencoder, 50 ms deadline)

Inside the real-time loop a batch cost **0.97x to 5.06x** its benchmark time (median 1.51x; by batch size: 4: 0.97x, 8: 1.08x, 16: 1.25x, 32: 2.22x, 64: 3.01x, 128: 5.06x, 1024: 1.51x, 2048: 1.51x, 4096: 1.60x). The most the autoencoder can handle within the deadline is 296,176 flows/s by the benchmark and 172,415 flows/s once calibrated. Loads below are relative to the calibrated figure.

| Policy | Load | Missed (live) | Predicted (calibrated) | Predicted (benchmark) | p99 live | p99 calibrated |
|---|---:|---:|---:|---:|---:|---:|
| Fixed batches (256 flows / 5 ms) | 5% | 0.0% | 0.0% | 0.0% | 6.16 ms | 6.49 ms |
| Fixed batches (256 flows / 5 ms) | 25% | 0.0% | 0.0% | 0.0% | 7.46 ms | 9.71 ms |
| Fixed batches (256 flows / 5 ms) | 50% | 0.0% | 97.8% | 0.0% | 25.35 ms | 2065.70 ms |
| Fixed batches (256 flows / 5 ms) | 75% | 93.7% | 99.0% | 0.0% | 767.89 ms | 4577.80 ms |
| Deadline-aware batching | 5% | 0.0% | 0.0% | 0.0% | 4.45 ms | 0.84 ms |
| Deadline-aware batching | 25% | 0.0% | 0.0% | 0.0% | 3.50 ms | 9.08 ms |
| Deadline-aware batching | 50% | 0.0% | 0.0% | 0.0% | 12.20 ms | 10.00 ms |
| Deadline-aware batching | 75% | 16.9% | 0.0% | 0.0% | 57.58 ms | 10.65 ms |
| Deadline-aware + tree fallback | 5% | 0.0% | 0.0% | 0.0% | 2.15 ms | 0.84 ms |
| Deadline-aware + tree fallback | 25% | 0.0% | 0.0% | 0.0% | 4.07 ms | 9.08 ms |
| Deadline-aware + tree fallback | 50% | 1.4% | 0.0% | 0.0% | 54.17 ms | 10.00 ms |
| Deadline-aware + tree fallback | 75% | 0.0% | 0.0% | 0.0% | 41.80 ms | 10.65 ms |

Measured on: Windows-11-10.0.26300-SP0, 8 CPUs, 1 thread(s) per detector call.
