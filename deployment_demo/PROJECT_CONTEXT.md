# Sherlock: Cross-topology intrusion detection for electrical distribution grids

## Research objective

The project evaluates whether a physics-informed intrusion detection model trained on two electrical network layouts can detect abnormal operation in a third, previously unseen layout. It integrates the trained model with an emulated supervisory control and data acquisition (SCADA) system and provides a browser-based interface for inspecting the electrical network, measurements, detection scores and alarm history.

## Dataset and model

The M5-F11 model is an XGBoost binary classifier trained on Sherlock Basic 01 and Semi-urban 02, with Rural 03 reserved for evaluation. The frozen model configuration records 114,904 training rows, 8,495 attack rows and 27 attack events. The classifier uses 100 trees, maximum depth 6 and learning rate 0.1. Its 11 input features are:

| Feature | Description |
|---|---|
| `zV`, `zP`, `zQ` | Scaled voltage-consistency, active-power and reactive-power residuals |
| `zmax` | Maximum scaled residual |
| `hot_share30`, `hot_bus_count` | Extent of elevated local residuals |
| `frozen_bus_pair_ratio` | Fraction of energized, eligible bus voltage/angle pairs exhibiting freeze-like behavior |
| `new_dead_no_state_change_ratio` | Newly de-energized buses without a corresponding reported state change |
| `local_voltage_ramp_max120` | Maximum local voltage ramp feature over a 120-second interval |
| `local_power_ramp_max120` | Maximum local power ramp feature over a 120-second interval |
| `local_current_ramp_max120` | Maximum local current ramp feature over a 120-second interval |

Electrical topology and reference measurement mappings are used in feature generation. Inference uses 180 preceding one-second observations as context. The alarm activates after three consecutive valid scores strictly above 0.5228574413061046 and clears when the score is at or below the threshold. The model and threshold remain fixed across the operational experiments.

## Cyber-physical testbed

PowerOwl represents the electrical components, and WATTSON runs the reconstructed Rural 03 electrical and communications scenario. The electrical model comprises 99 buses, 101 lines, 96 loads, 102 generators, 90 storage units, 204 switches, two transformers and one external grid. The ICT model includes 60 RTUs reporting IEC 60870-5-104 measurements to the control center.

The SCADA collector receives CCX measurement notifications and assembles one-second observations covering 1,582 monitored points. The inference adapter checks point identity, units, scale, freshness and time-series continuity, then supplies the aligned process-state measurements to M5-F11. The system retains 1,580 strict shared model input fields after excluding two ambiguous transformer tap-position fields. Inference history resets upon invalid observations or discontinuity.

The deployment supervisor coordinates scenario preparation, simulator startup, collector readiness, continuous inference, health monitoring and shutdown. The web dashboard presents simulated physical state, observed telemetry, scores and alarm transitions. V3.1 adds component diagnostics, a recorded-event catalog and an evidence journal. The diagnostic rules compare monitored values with a captured baseline and configured electrical limits.

## Full Rural 03 evaluation

The original recording comprises 43,206 observations at one-second intervals (43,205 seconds elapsed), including 33,115 normal and 10,091 malicious observations. There are 28 malicious events: eight Industroyer, six ARP spoofing/DoS, nine Drift-off and five Control-and-Freeze events. The normal intervals include eight legitimate electrical control events.

After the initial 180-row context, the offline evaluation produced 4,243 true positives, 5,848 false negatives, 32,790 true negatives and 145 false positives. Event recall was 21/28 (75%); sample recall was 42.05%, precision 96.70% and false-positive rate 0.44%.

## Operational Replay 01

The first three chronological malicious events were replayed through the deployed inference adapter and alarm bridge. Each interval was accompanied by 180 seconds of preceding context and 180 seconds of recovery. The run processed 2,333 observation tuples, including 540 context rows, 1,253 malicious rows and 540 recovery rows. It generated 1,793 scored predictions and two alarm activations. The computation took 437.59 seconds.

| Recorded event | Malicious observations | Detection delay | Peak score | Alarmed malicious observations |
|---|---:|---:|---:|---:|
| Industroyer | 173 | 66 s | 0.992883 | 107 |
| ARP spoofing / DoS | 109 | 57 s | 0.811563 | 50 |
| Drift-off | 971 | Undetected | 0.317274 | 0 |

The replay produced 157 true positives, 1,096 false negatives, 522 true negatives and 18 false positives. Event recall was 66.67%, sample recall 12.53%, precision 89.71% and false-positive rate 3.33%.

### Industroyer

The recorded event targeted `switch.79` and `switch.161`. Both were reported open; associated `bus.40` and `bus.84` reported zero voltage within 10–11 seconds of attack onset. The alarm activated at 66 seconds and cleared at 191 seconds, after the labeled malicious interval. Both switches remained reported open and both buses remained at zero voltage in subsequent recovery observations.

### ARP spoofing / DoS

The original Rural configuration identifies `arp6` and targets RTU 112 and RTU 113. The configured duration was 102 seconds and the recorded malicious interval contained 109 observations. Control-center logs record initial connection failures at approximately 14.0 and 16.5 seconds relative to the first malicious observation, respectively. Each RTU had 30 logged reconnection cycles. Their monitored values exhibited extended unchanged intervals. The model alarm activated at 57 seconds and cleared at 107 seconds; IEC 104 session restoration was recorded at approximately 102.7 and 106.1 seconds, respectively. The targeted RTUs monitor 26 points each, associated with `bus.19` and `bus.21`. These are the communication and process-state observations underlying the event report.

### Drift-off

The third event targeted measurements associated with `load.44`. The score remained below the alarm threshold throughout the 971 malicious observations. Its peak score was 0.317274.

### Component audit

Audit Replay 02 aligned all 2,333 selected recording rows with independent equipment diagnostic indicators. Both Industroyer target switches were flagged in 169 of 173 malicious observations. Diagnostic indicators were also generated throughout all 1,080 preceding-context and recovery observations.

## Live experiments

The reconstructed WATTSON environment supplied newly generated IEC 104 telemetry for normal-operation trials.

| Run | Electrical condition | Valid observations | Scored predictions | Alarms | Median end-to-end latency |
|---|---|---:|---:|---:|---:|
| D1 Run06 | Moderated load profile | 1,500 | 1,320 | 0 | 342.46 ms |
| D2-A Run01 | 5% wind-generation curtailment | 1,500 | 1,320 | 0 | 345.68 ms |
| Deployment V2 | Continuous normal operation | 1,326 | 1,146 | 0 | 343.97 ms |

D1 and D2-A each exercised 49 scheduled electrical states over a 720-second ramp, followed by baseline restoration. Both runs completed with continuous valid inference and zero resets. Feature replay reproduced 858 predictions per run exactly. During restoration, the freeze-like feature raised the score to 0.411064 for 75 consecutive observations in each run; the receipt timestamps continued advancing.

V2 operated for 22 minutes 5 seconds of inference, with 180 warm-up observations and 1,146 scored observations. The median inference time was 257.32 ms, maximum end-to-end latency was 478 ms, and all 228 health checks succeeded. The collector received 1,757,898 measurement notifications. V2 removed the fixed inference-frame limit and retained continuous operation until operator shutdown.

## Results and demonstration

The research establishes cross-topology evaluation on Rural 03, integration of the frozen M5-F11 classifier with a simulated SCADA network, one-second live inference, operational alarm processing on recorded attacks and component-level evidence inspection. The interactive HTML demonstration presents the three recorded attack windows and their actual scores and alarm transitions. The accompanying bilingual reports provide experimental results and event timelines.

## Limitations and further work

- The live normal-operation experiments and recorded malicious-event replay were separate experiments. End-to-end live attack execution and detection remain to be evaluated.
- M5-F11 outputs a grid-level anomaly score. It does not independently classify attack type or localize affected equipment. Component indicators are separate diagnostic rules; their static baseline also generates normal-operation flags.
- Original replay values do not carry individual notification receipt timestamps. Replay uses schema-compatible receipt-time fixtures; the original CCX logs provide independent communication evidence for the ARP incident. Individual feature contributions to its alarm remain unisolated.
- A communication-availability alarm using per-RTU connection state and telemetry freshness is a proposed extension. It has not been deployed or evaluated.
- Drift-off was missed in Operational Replay 01. Legitimate electrical stabilization also increases the freeze-like feature; operating-condition coverage and feature robustness require further evaluation.
- Continuous V2 operation beyond the former 1,500-frame cap has not been experimentally verified. V3.1 integration requires validation on the intended installation.
- The historical operational evaluator omits event 21 from its benign-label set. This does not affect the first three replay windows; correct the label handling before extending that evaluator to the full recording.
