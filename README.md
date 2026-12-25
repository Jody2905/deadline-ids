# Deadline-aware intrusion detection

**Can an anomaly-based intrusion detector judge every network flow before a deadline, and what should it do when it can't?**

My [previous project](https://github.com/Jody2905/ae-ids-cicids2017) showed that an autoencoder trained only on normal CIC-IDS2017 traffic catches most unseen floods and scans. Accuracy, though, is measured offline: the model reads a file and takes as long as it needs. A detector that sits on a live network has to give each verdict while it can still be acted on (blocking a connection, alerting an analyst), and the attacks that matter most, floods, are exactly the ones that push the detector past its capacity.

This project treats intrusion detection as a **real-time system**. Every flow has a deadline; the detector is a processor with a measured cost per batch; and the question is which scheduling policy keeps verdicts on time, and attacks caught, as load grows.

## Research questions

1. **Throughput.** How many flows per second can each detector judge on a laptop CPU, one at a time and with batching?
2. **Scheduling under load.** As traffic approaches and exceeds capacity, how do four scheduling policies compare on deadline misses, latency and attacks caught on time?
3. **Overload as an attack ("smoke screen").** If an attacker floods the network, do quieter attacks (port scans, brute force, web attacks, botnets) slip through while the detector is overwhelmed? Which policy resists this?
4. **Does the simulation hold up?** Do results from the simulator match the real detector running on the wall clock?

## Method

| Part | What it does |
|---|---|
| Detectors | The autoencoder, Isolation Forest and Random Forest trained in [ae-ids-cicids2017](https://github.com/Jody2905/ae-ids-cicids2017), plus two cheap fallbacks: **tree**, a single depth-6 decision tree trained on the same labelled split as the Random Forest and run on raw features (no preprocessing), and **zmax**, the largest absolute standardised feature value of a flow, thresholded on benign validation flows (unsupervised). |
| Cost model (`rtids-bench`) | Times preprocessing + model for batches of 1 to 4,096 real test flows on this machine (one CPU thread, as on a sensor). |
| Verdicts (`rtids-score`) | Each detector's verdict on every test flow, computed once. |
| Traffic | Real test flows with synthetic timing (the CSVs have no usable arrival times). **Steady:** Poisson arrivals at 10% to 300% of each detector's *deadline-feasible* capacity: the most it can handle using batches no longer than half the deadline. **Smoke screen:** background traffic at 30% of the autoencoder's capacity, a DoS/DDoS flood of 0x to 8x that load between t = 3 s and 7 s, and quiet attacks arriving throughout. |
| Simulator (`rtids-run`) | Discrete-event simulation using the measured costs. A verdict later than *arrival + deadline* counts as a miss. Deadlines: 10, 50 and 200 ms. 3 seeds per setting. |
| Validation (`rtids-live`) | First calibrates: runs the real model in a real-time loop at light, medium and heavy load and measures how much each batch size really costs compared with the benchmark. Then replays traces against the real model on the wall clock with the same scheduling rules, and compares misses and latency with the simulator using benchmark costs and using calibrated costs. Every batch is logged to `results/live_batches.csv`. |

**Scheduling policies**

| Policy | Rule | Real-time systems idea |
|---|---|---|
| One flow at a time | Judge flows in arrival order, one per model call | Baseline |
| Fixed batches | Wait for 256 flows or 5 ms, whichever comes first | Common in streaming systems |
| Deadline-aware batching | When free, judge every waiting flow in one batch if that meets the oldest flow's deadline. Under overload, judge the largest group of the *newest* flows that can all still make it, and drop the older ones | Earliest-deadline-first (EDF) scheduling with load shedding |
| Deadline-aware + tree / + zmax fallback | As above, but under overload the round goes to a cheap fallback detector that can clear the queue in time: a weaker verdict instead of none. The main model takes over again once the queue fits its deadline | Graceful degradation / imprecise computation |

With equal relative deadlines, arrival order *is* earliest-deadline-first order, which is optimal on one processor when the system is not overloaded. The interesting behaviour is under overload.

**Metrics:** share of flows that missed the deadline; median and 99th-percentile latency; **on-time recall** (attacks flagged before their deadline); on-time false-positive rate; share of flows judged by the fallback.

## Key findings

Full write-up: **[paper.md](paper.md)**. Measured on a Windows 11 laptop (8 CPUs, one thread per detector call), 50 ms deadline.

1. **Batching is essential, but fixed batches fail early.** Batching made the detectors 100x to 1,000x faster; one flow at a time, the Random Forest handles only 89 flows per second. But fixed 256-flow batches pushed the autoencoder from no missed deadlines at 75% load to 91.8% at 100%, and made the Random Forest miss 97.5% of verdicts at half load.
2. **Deadline-aware batching with load shedding degrades gradually.** The Random Forest met every deadline up to full capacity with its full 99.5% recall.
3. **A fallback only helps if it still detects attacks.** A tiny decision tree (depth 6, 0.3 us per flow) kept the Random Forest at **0% missed deadlines and 97.5% of attacks caught at twice capacity**, and raised the autoencoder from 24.7% to 54.7% of attacks caught. The unsupervised zmax fallback caught 0% of attacks on real traffic, so under overload it left the autoencoder catching **0.3%**: worse than simply dropping flows.
4. **Floods work as a smoke screen.** A 4x DoS flood cut on-time detection of quiet attacks (scans, brute force, web, bot) from 12.3% to 5.7% with deadline-aware batching and 0.2% with fixed batches. With the tree fallback it stayed at 26.3%, because the tree recognises those families (see the paper for why this isn't the flood "helping").
5. **Benchmarks are optimistic.** Inside the real-time loop, batches cost up to 5x their benchmark time, cutting usable capacity by 42%. The simulator matched the live detector up to half load; near saturation, real runs missed deadlines the model did not predict.

## Results

<!-- results:start -->
_Generated by `rtids-report`._

![Deadline misses and on-time detection vs load](results/figures/load_ae.png)

![Quiet attacks during a flood](results/figures/flood.png)

### Throughput: what batching buys

| Detector | One flow at a time | Best with batching | Speed-up | Within a 50 ms deadline | Recall | False positives |
|---|---:|---:|---:|---:|---:|---:|
| Autoencoder | 2,949 flows/s | 296,176 flows/s | 100x | 296,176 flows/s | 77.6% | 4.2% |
| Isolation Forest | 44 flows/s | 45,368 flows/s | 1,041x | 5,212 flows/s | 1.7% | 2.5% |
| Random Forest | 89 flows/s | 71,646 flows/s | 802x | 44,487 flows/s | 99.5% | 0.1% |
| Tiny tree fallback | 4,268 flows/s | 3,264,525 flows/s | 765x | 3,264,525 flows/s | 96.4% | 0.4% |
| zmax fallback | 43,573 flows/s | 733,787 flows/s | 17x | 733,787 flows/s | 0.0% | 0.1% |

### Steady load, 50 ms deadline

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

### Smoke-screen flood: quiet attacks caught on time while the flood is running

| Policy | 0x flood | 1x flood | 2x flood | 4x flood | 8x flood |
|---|---:|---:|---:|---:|---:|
| Fixed batches (256 flows / 5 ms) | 12.3% | 12.8% | 4.1% | 0.2% | 0.1% |
| Deadline-aware batching | 12.3% | 12.8% | 13.0% | 5.7% | 2.9% |
| Deadline-aware + tree fallback | 12.3% | 12.8% | 13.0% | 26.3% | 36.1% |
| Deadline-aware + zmax fallback | 12.3% | 12.8% | 13.0% | 0.0% | 0.0% |
| One flow at a time | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |

### Simulator vs real run (autoencoder, 50 ms deadline)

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

<!-- results:end -->

### What to look for

- **The batching gap.** Batching made the autoencoder 100x faster per flow and the forests 800 to 1,000x faster, because a scikit-learn call has milliseconds of fixed overhead. "One flow at a time" is always overloaded at these loads: its own capacity is a tiny fraction of the batched capacity that the load axis is measured against.
- **Where each curve breaks.** Fixed batches break early, because a fixed batch size can't adapt to the load (the autoencoder went from 0% missed deadlines at 75% load to 64% at 90%). Deadline-aware batching holds close to 100% load and then sheds flows gradually rather than collapsing. With the tree fallback, both forests missed no deadlines even at twice capacity, trading some accuracy for timeliness; the autoencoder still missed 37% there.
- **Recovery time.** After the flood ends, plain deadline-aware batching keeps missing for a while as it clears its backlog; the fallback recovers immediately.
- **A fallback is only as good as its detection.** On the real data the unsupervised zmax fallback caught 0% of attacks: it met deadlines but was blind, so under overload it did *worse* than simply shedding flows. Compare it with the tree fallback, and check per-family recall in `results/verdicts_summary.json`.

## Setup (Windows PowerShell)

This project uses the trained models and processed data from **ae-ids-cicids2017**, so finish that one first (`ids-prepare` and `ids-train`). Keep both repos side by side:

```
C:\Projects\ae-ids-cicids2017
C:\Projects\deadline-ids
```

```powershell
cd C:\Projects\deadline-ids
..\ae-ids-cicids2017\.venv\Scripts\Activate.ps1     # reuse the same environment
pip install -e ".[dev]"
pytest                                               # simulator checks, no data needed
```

## Run it

```powershell
rtids-bench          # time each detector at batch sizes 1..4096      (~2 min)
rtids-score          # every detector's verdict on every test flow    (a few min)
rtids-run            # experiment grid: steady load + smoke screen    (~10-15 min)
rtids-live           # real-time validation of the simulator           (~1 min)
rtids-report         # figures, results\summary.md, README results
```

Everything is written to `results\`. Close heavy programs (including Ollama) while running `rtids-bench` and `rtids-live`, since they measure time on your machine. `rtids-run --quick` runs a small grid for a smoke test.

**Trying it without the real data:** in `ae-ids-cicids2017`, run its fake-data smoke test, then point this project at those outputs:

```powershell
$A = "..\ae-ids-cicids2017"
rtids-bench --ae-ids $A --data $A\data\fake\flows.parquet --models $A\data\fake\models --results $A\data\fake\results --out results\fake
rtids-score --ae-ids $A --data $A\data\fake\flows.parquet --models $A\data\fake\models --results $A\data\fake\results --out results\fake
rtids-run --results results\fake --quick
rtids-report --results results\fake --readme ""
```

## Limitations

- **Synthetic timing.** Flows and verdicts are real, but arrival times are generated, because the MachineLearningCSV files carry no usable timestamps. The GeneratedLabelledFlows version of CIC-IDS2017 does, and replaying its real timing is the obvious next step.
- **Deadlines start when a flow is exported.** CICFlowMeter only produces a flow's features after the flow ends, so "on time" here means on time after export, not before the connection finishes.
- **One machine, one core.** Costs are measured on one laptop with one thread per call. More workers (`--workers`) scale capacity, but the ranking of policies is the result worth reporting, not the absolute numbers.
- **Benchmarks are not the real loop.** A batch can cost more inside a real-time loop than in a benchmark (gathering flows, Python's loop, the operating system's scheduler). `rtids-live` measures this ratio on your machine and reports how well the simulator predicts the live run with and without calibration.
- **The tree fallback is supervised.** Like the Random Forest, it only knows attack families in its training data; unlike the autoencoder, it can't be expected to catch new ones. zmax is the unsupervised alternative, and it failed on real CIC-IDS2017 traffic.

## Related

- [ae-ids-cicids2017](https://github.com/Jody2905/ae-ids-cicids2017): the detectors used here and their offline accuracy.
- CIC-IDS2017: Sharafaldin, Lashkari and Ghorbani, *Toward Generating a New Intrusion Detection Dataset and Intrusion Traffic Characterization*, ICISSP 2018.
- Liu and Layland, *Scheduling Algorithms for Multiprogramming in a Hard-Real-Time Environment*, JACM 1973 (EDF optimality).
- Liu, Lin, Shih, Yu, Chung and Zhao, *Algorithms for Scheduling Imprecise Computations*, IEEE Computer 1991 (graceful degradation).
