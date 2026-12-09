# Deadline-Aware Intrusion Detection: Scheduling Anomaly and Supervised Detectors Under Real-Time Load

**Jody-Ann Trimmingham**
Code and data pipeline: [github.com/Jody2905/deadline-ids](https://github.com/Jody2905/deadline-ids), building on [github.com/Jody2905/ae-ids-cicids2017](https://github.com/Jody2905/ae-ids-cicids2017)

---

## Abstract

Intrusion detectors are usually evaluated offline, where a model may take as long as it needs. A deployed detector must judge each network flow while the verdict can still be acted on, and the attacks that matter most, floods, are exactly the ones that push it past capacity. We treat flow-based intrusion detection on CIC-IDS2017 as a real-time scheduling problem. Using costs measured on a laptop CPU for an autoencoder, an Isolation Forest, a Random Forest and two cheap fallback detectors, we simulate and then replay on the wall clock four scheduling policies under steady overload and under a "smoke screen" attack, in which a DoS flood hides quieter attacks. Batching raises throughput by 100× to 1,000×, but fixed-size batching fails well before capacity. Deadline-aware batching with load shedding holds up to capacity and degrades gradually beyond it. A fallback detector helps only if it still detects attacks: a shallow decision tree raised on-time detection at twice capacity from 24.7% to 54.7% for the autoencoder, and kept the Random Forest at 97.5% with no missed deadlines, while an unsupervised max-z-score fallback met deadlines but caught almost nothing, leaving the system worse off than if it had simply dropped the excess flows. Finally, batch costs inside a real-time loop were up to 5× their benchmark values, cutting usable capacity by 42%. Simulations of real-time detectors therefore need to be calibrated in the loop.

## 1. Introduction

Machine-learning intrusion detection systems (IDS) are compared by accuracy: recall, false-positive rate, sometimes detection of attack families never seen in training. In earlier work I trained an autoencoder on benign CIC-IDS2017 traffic and showed that it detects most floods and scans, including families held out from training. That evaluation, like most, read flows from a file.

A detector on a live network is a real-time system. Each flow record has a useful lifetime: a verdict that arrives after a connection could have been blocked, or after an analyst needed the alert, has little value. Three properties make this hard:

1. **Per-call overhead dominates.** Judging one flow at a time wastes most of the CPU on fixed costs, so detectors must batch, and batching makes flows wait.
2. **Load is adversarial.** Floods are attacks, so the busiest moments are also the most dangerous. An attacker can flood the network to blind the detector while a quieter attack proceeds (a *smoke screen*).
3. **Benchmarks are optimistic.** Costs measured in isolation leave out the gathering, scheduling and operating-system effects of a real loop.

We ask four questions:

- **RQ1:** How many flows per second can each detector judge on a laptop CPU, one at a time, with batching, and within a deadline?
- **RQ2:** Which scheduling policy keeps verdicts on time, and attacks caught, as load approaches and exceeds capacity?
- **RQ3:** Does a flood hide quieter attacks, and can scheduling or a fallback detector prevent it?
- **RQ4:** Does a simulator built on benchmark costs predict the real detector running on the wall clock?

## 2. Background

**Dataset and detectors.** CIC-IDS2017 (Sharafaldin et al., 2018) contains five days of labelled flows from a testbed network, with 78 statistical features per flow produced by CICFlowMeter. The detectors come from the companion repository: an autoencoder trained only on benign traffic, which flags flows it reconstructs poorly; an Isolation Forest, also unsupervised; and a supervised Random Forest. On the 878,342 test flows used here they reach 77.6%, 1.7% and 99.5% recall at 4.2%, 2.5% and 0.1% false-positive rates respectively.

**Real-time scheduling.** When every job has the same relative deadline, serving jobs in arrival order is the same as earliest-deadline-first (EDF), which is optimal on one processor when the system is not overloaded (Liu and Layland, 1973). Under overload EDF can collapse, which is why practical systems add admission control or load shedding. *Imprecise computation* (Liu et al., 1991) offers a different trade: under pressure, give a cheaper, approximate result on time instead of an exact one too late.

## 3. Method

### 3.1 Cost model

For every detector we time the complete path a deployed detector runs (log-scaling and standardising the raw features, then the model) on batches of 1 to 4,096 real test flows, on one CPU thread, and record the median time per batch. A detector's *deadline-feasible capacity* for a deadline *D* is its best throughput using batches that take at most *D*/2: a flow may wait for one batch to finish and then ride in the next.

### 3.2 Fallback detectors

- **zmax** (unsupervised): the largest absolute standardised feature value of a flow, thresholded at the 99th percentile of benign validation flows.
- **tree** (supervised): one decision tree of depth 6, trained on the same labelled split as the Random Forest and applied to raw features, so it needs no preprocessing. It reached 96.4% recall at a 0.4% false-positive rate.

### 3.3 Scheduling policies

| Policy | Rule |
|---|---|
| One flow at a time | Arrival order, one flow per model call |
| Fixed batches | Wait for 256 flows or 5 ms, whichever comes first |
| Deadline-aware batching | Judge every waiting flow in one batch if that meets the oldest flow's deadline; otherwise judge the largest group of the *newest* flows that can all still make it, and drop the older ones (load shedding) |
| Deadline-aware + fallback | As above, but under overload hand the round to a fallback detector (tree or zmax); the main detector resumes once the queue fits its deadline |

A verdict later than arrival + *D* counts as a miss. A flow's verdict is the main detector's or the fallback's, depending on which judged it in time.

### 3.4 Traffic

The CSV files carry no usable timestamps, so flows and verdicts are real but arrival times are synthetic.

- **Steady:** Poisson arrivals at 10% to 300% of each detector's deadline-feasible capacity, flows drawn from the test set's natural mix; 3 seeds per setting.
- **Smoke screen:** benign background at 30% of the autoencoder's capacity for 10 s; a DoS/DDoS flood of 0× to 8× that rate between t = 3 s and 7 s; quiet attacks (PortScan, brute force, web attacks, botnet) at 1% of the background rate throughout. We measure how many quiet attacks arriving *during* the flood are caught on time.

### 3.5 Simulation and live validation

A discrete-event simulator applies each policy using the measured costs. To test it, a live runner replays the same traces against the real preprocessing and model on the wall clock with identical scheduling rules. Before validating, it calibrates: it runs the real detector in the loop at 10%, 50% and 90% load and records the ratio of actual to benchmark cost for each batch size. Live runs are then compared with the simulator using both benchmark and calibrated costs.

All results use a 50 ms deadline unless stated, on a Windows 11 laptop with 8 CPUs, one thread per detector call.

## 4. Results

### 4.1 Throughput (RQ1)

| Detector | One flow at a time | Best with batching | Speed-up | Within 50 ms |
|---|---:|---:|---:|---:|
| Autoencoder | 2,949 flows/s | 296,176 flows/s | 100× | 296,176 flows/s |
| Isolation Forest | 44 flows/s | 45,368 flows/s | 1,041× | 5,212 flows/s |
| Random Forest | 89 flows/s | 71,646 flows/s | 802× | 44,487 flows/s |
| Tree fallback | 4,268 flows/s | 3,264,525 flows/s | 765× | 3,264,525 flows/s |
| zmax fallback | 43,573 flows/s | 733,787 flows/s | 17× | 733,787 flows/s |

One flow at a time, no detector could keep up with even a small office network; the Random Forest manages 89 flows per second. Batching changes that by two to three orders of magnitude, because each scikit-learn or PyTorch call carries fixed overhead. The deadline then caps batch size: the forests lose 38% (Random Forest) and 89% (Isolation Forest) of their best throughput to stay within 50 ms, and neither can meet a 10 ms deadline at all, because a single call already takes more than 5 ms. Per-flow cost for the autoencoder was lowest at around 512 to 1,024 flows and rose again for larger batches, most likely as batches outgrow the CPU cache, so "bigger is always better" does not hold.

### 4.2 Scheduling under steady load (RQ2)

Share of flows missing the 50 ms deadline / attacks caught on time ([figure](results/figures/load_ae.png)):

| Detector | Policy | 50% load | 100% load | 200% load |
|---|---|---|---|---|
| Autoencoder | Fixed batches | 0.0% / 77.6% | 91.8% / 6.3% | 98.5% / 1.2% |
| Autoencoder | Deadline-aware | 0.0% / 77.6% | 35.9% / 49.8% | 68.0% / 24.7% |
| Autoencoder | Deadline-aware + tree | 0.0% / 77.6% | 4.8% / 77.5% | 37.0% / 54.7% |
| Autoencoder | Deadline-aware + zmax | 0.0% / 77.6% | 19.3% / 31.4% | 46.5% / 0.3% |
| Random Forest | Fixed batches | 97.5% / 2.6% | 99.4% / 0.6% | 99.8% / 0.2% |
| Random Forest | Deadline-aware | 0.0% / 99.5% | 0.0% / 99.5% | 37.7% / 62.1% |
| Random Forest | Deadline-aware + tree | 0.0% / 99.5% | 0.0% / 99.5% | 0.0% / 97.5% |
| Random Forest | Deadline-aware + zmax | 0.0% / 99.5% | 0.0% / 99.5% | 0.0% / 41.4% |

Three patterns stand out.

*Fixed batches fail early.* The autoencoder with fixed batches went from no misses at 75% load to 91.8% at 100%. For the Random Forest, a 256-flow batch plus its 5 ms wait already overruns the deadline, so fixed batching missed 97.5% of verdicts at half load. A batch size that suits one detector and one load is wrong for another.

*Deadline-aware batching degrades gradually.* Because it sheds the oldest flows instead of batching them, batches stay large and the detector keeps judging close to its capacity. The Random Forest met every deadline up to capacity with its full 99.5% recall.

*Fallbacks help only if they detect.* With the tree fallback the autoencoder still caught 77.5% of attacks at full load, the same as unloaded, and 54.7% at twice capacity. Paired with the Random Forest it missed no deadlines and caught 97.5% of attacks at twice capacity. The zmax fallback reduced missed deadlines too, but because it caught 0.0% of attacks on this data, its on-time verdicts were empty: at twice capacity the autoencoder caught 0.3% of attacks with it, against 24.7% with no fallback at all. *A timely verdict from a blind detector is worse than no verdict, because it displaces the real one.*

### 4.3 The smoke screen (RQ3)

Quiet attacks caught on time while the flood is running ([figure](results/figures/flood.png)):

| Policy | No flood | 1× | 2× | 4× | 8× |
|---|---:|---:|---:|---:|---:|
| Fixed batches | 12.3% | 12.8% | 4.1% | 0.2% | 0.1% |
| Deadline-aware | 12.3% | 12.8% | 13.0% | 5.7% | 2.9% |
| Deadline-aware + tree | 12.3% | 12.8% | 13.0% | 26.3% | 36.1% |
| Deadline-aware + zmax | 12.3% | 12.8% | 13.0% | 0.0% | 0.0% |

Floods work as a smoke screen. Under fixed batching, a 4× flood cut on-time detection of quiet attacks to 0.2%; even deadline-aware batching fell to 5.7% at 4× and 2.9% at 8×. With the tree fallback, detection of quiet attacks *rose* during the flood, to 26.3% at 4× and 36.1% at 8×. This should not be read as the flood helping. The autoencoder catches few of these particular families (12.3% with no flood), while the supervised tree was trained on them; during the flood, more quiet attacks are judged by the tree. The honest conclusion is narrower: with a fallback that knows the attack, the smoke screen no longer works, and the flood's own timeline shows the tree fallback holding missed deadlines near 25% during an 8× flood, against about 77% for deadline-aware batching alone.

### 4.4 Simulator versus the real loop (RQ4)

Inside the real-time loop, batches cost 0.97× to 5.06× their benchmark time (median 1.51×), with the largest gap at mid-sized batches of 32 to 128 flows (2.2× to 5.1×). The autoencoder's deadline-feasible capacity fell from 296,176 flows/s by the benchmark to 172,415 flows/s once calibrated, 42% less.

At loads relative to the calibrated capacity:

- Up to 50% load, live runs and the simulator agreed for both deadline-aware policies (0.0% to 1.4% misses live, 0.0% predicted), and the tree-fallback policy had no misses at 75% load.
- At 75% load, plain deadline-aware batching missed 16.9% live against 0.0% predicted. Average costs cannot capture timing jitter near saturation.
- For fixed batches, the uncalibrated simulator predicted 0.0% misses at 75% load against 93.7% live; the calibrated simulator predicted 99.0%. Calibration fixed the gross error, but it over-predicted misses at 50% load (97.8% against 0.0% live). Ratios measured under one policy's batch sizes do not transfer perfectly to another's.

Across three full runs on the same laptop, absolute throughput varied by up to 2× with the machine's power state (the autoencoder's best rate ranged from 148,784 to 297,122 flows/s), but the ranking of policies was the same every time.

## 5. Discussion

**Schedule for deadlines, not for batch size.** A fixed batch size encodes one guess about load and cost. Deadline-aware batching adapts both, and shedding the oldest flows rather than serving them keeps throughput high under overload.

**Design the degraded mode as carefully as the main detector.** The most consequential choice in this study was not the scheduler but the fallback. An unsupervised fallback that looked reasonable on paper failed completely on real traffic, and made overload worse in the measure that matters, attacks caught on time.

**The two kinds of detector complement each other.** The autoencoder's value is catching families it never saw (shown in the companion repository), but it is expensive and weak on some quiet attacks. A tiny supervised tree is 10× cheaper per flow, needs no preprocessing, and is strong on known families. Using the tree when the system is overloaded gives timely coverage of known attacks while keeping the autoencoder for everything else.

**Keep a margin.** Live runs stayed reliable up to about half of calibrated capacity and began to miss deadlines at 75%. As in other real-time systems, a detector should be provisioned so that normal traffic uses well under its capacity.

## 6. Limitations

- **Synthetic arrival times.** Flows, features and verdicts are real, but timing is generated. Replaying CIC-IDS2017's labelled flows with their recorded timestamps is the natural next step.
- **Deadlines start at flow export.** CICFlowMeter produces a flow's features after the flow ends, so "on time" here means on time after export, not before the connection completes.
- **One machine, one thread per call.** Absolute numbers depend on the machine and its power state; the comparisons between policies are the result.
- **Calibration depends on the batch sizes observed.** Batch sizes not seen during calibration use the nearest observed ratio, and ratios measured under one policy transferred imperfectly to fixed batching.
- **The tree fallback is supervised.** It only knows attack families in its training data. Its success in the smoke-screen test reflects that knowledge; against an unseen attack family, it would offer much less.
- **Single dataset.** CIC-IDS2017 has known labelling and feature artefacts; results should be checked on a second dataset such as CSE-CIC-IDS2018 or UNSW-NB15.

## 7. Conclusion

Treating intrusion detection as a real-time system changes which design choices matter. Batching is essential, but fixed batches fail before capacity; deadline-aware batching with load shedding holds up to capacity and degrades gradually after it. Under overload, a cheap fallback can preserve detection, here raising on-time detection at twice capacity from 24.7% to 54.7% for the autoencoder and keeping the Random Forest at 97.5% with no missed deadlines, but only if the fallback still detects attacks. A blind fallback is worse than none. And because real loops cost more than benchmarks, simulations of real-time detectors should be calibrated against the running system before they are trusted.

## References

- Sharafaldin, I., Lashkari, A. H., and Ghorbani, A. A. (2018). Toward generating a new intrusion detection dataset and intrusion traffic characterization. *ICISSP 2018*.
- Liu, C. L., and Layland, J. W. (1973). Scheduling algorithms for multiprogramming in a hard-real-time environment. *Journal of the ACM*, 20(1).
- Liu, J. W. S., Lin, K.-J., Shih, W.-K., Yu, A. C., Chung, J.-Y., and Zhao, W. (1991). Algorithms for scheduling imprecise computations. *IEEE Computer*, 24(5).
- Trimmingham, J.-A. (2026). Autoencoder-based intrusion detection on CIC-IDS2017. github.com/Jody2905/ae-ids-cicids2017.
