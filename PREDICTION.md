# Prediction for the next GitHub test

Fixed on 2026-12-28 07:54 UTC, before any run with this setting. Do not change this file after a run starts. Put corrections in a new file.

- Fitted on: run 52183661081 only (105 counted runs, 5 machines), `all-logs-13.zip`, SHA-256 `53689c7582129028933944ebc726fb2ad7900d264151c278b9e383d54a91bced`
- Test bed code: commit `a60c242fa1b8b41de1499f413d8e93c9091738f9`
- Script: `pick_testbed.py` in this folder prints every number below.

## The one setting

| Setting | Now | Picked |
| --- | --- | --- |
| CPU | 1 | **1** (no change) |
| Memory | 2 GiB | **1.5 GiB** (`1536Mi`) |
| Helm wait before it goes back by itself | 180 s | **30 s** |
| Bad probes in a row before going back | 5 | **3** |
| Everything else (watch 180 s, scan gate, one copy, rolling) | same | same |

## How it was picked

The space has 378 combinations: CPU 0.5, 0.75, 1; memory 1, 1.5, 2 GiB; wait 20, 30, 45, 60, 90, 120, 180 s; bad probes 2, 3, 4, 5, 6, 8. All were tried, so no evolutionary search was needed. 60 are inside the limits. One of them is at least as good as the others on every goal, so the weights do not matter.

| Limit (the margins are our assumptions) | Measured | Result |
| --- | --- | --- |
| Must carry the 80% load | busy share at 80% load: 81% with 1 CPU, 106% with 0.75, 166% with 0.5 | 1 CPU |
| Memory at least 1.25 x the highest use | highest 1.19 GiB, in overload | at least 1.49 GiB, so 1.5 |
| Wait at least 3 x the slowest good start | slowest 8.3 s of 80 starts | at least 25 s, so 30 |
| Bad probes: longest row in good normal releases, plus 2 | longest row 1 | 3 |

The busy share for 0.75 and 0.5 CPU is calculated from image times measured at 50% load.
Leaving out one machine at a time gives the same setting, except without machine 4, where bad probes becomes 2.

**Not tuned:** watch time and scan gate. We chose ourselves when F5 starts to fail (60 s) and which flaws are planted, so tuning on them would only fit our own test.

## Predicted numbers

Middle of 5 machines (lowest to highest machine).

| What | Now, measured | Picked, predicted | Prediction is wrong if |
| --- | --- | --- | --- |
| Recovery F1 to F4 | 180 to 182 s | 30 to 32 s (28 to 33) | the middle for any of them is outside 26 to 36 s |
| Recovery F5 | 14 s (14 to 16) | 10 s (10 to 12) | the middle is outside 8 to 12 s |
| Recovery F6 (found by the smoke test, not by probes) | 32 s (30 to 36) | 32 s, no change | the middle is outside 28 to 38 s |
| Recovery, mean of the six faults | 129 s | 28 s (27 to 28) | outside 24 to 33 s |
| F5, seconds of errors | 12 s (12 to 16) | 8 s (8 to 12) | the middle is outside 6 to 10 s |
| F5, images lost | 11 (6 to 13) | about 8 (4 to 10) | not lower than the normal setting |
| Normal releases that pass | 30 of 30 | all | 2 or more of 30 fail |
| Pipeline time, normal release | 32.3 s (25.9 to 39.6) | no change | more than 10% from the normal setting |
| Resource use, normal release | 32.5% (32.2 to 39.0) | 35.1% (34.8 to 42.3) | not higher than the normal setting |
| Cost per hour (calculated) | $0.0378 | $0.0347 (8.3% less) | cannot be wrong, it is only a price sum |
| Cost per normal release (calculated) | $0.00207 | $0.00190 | follows from the line above |
| More images, up to 120% load | 10 of 10 released | 10 of 10, no container stopped for memory | any container is stopped for memory |
| Load jump with neighbour | 0 of 10 pass, recovery about 131 s | **no better:** most still go back by mistake, recovery about the same | 3 or more of 10 pass |

## What is a real test and what is not

- F1 to F4 recover faster almost by definition: Helm waits 30 s instead of 180 s. The real question is whether good releases still pass with the shorter wait.
- 1.5 GiB was never run. It lies between two measured sizes, but the highest use was measured with a 2 GiB limit and with samples some seconds apart. This is the riskiest part.
- 30 of 30 passes only shows that the true pass rate is probably above 89%. The next test cannot prove a small rise in false alarms.
- The stand-in model starts in about 6 s. A real model may load slower, so carry over the rule (3 x the slowest good start), not the number 30 s.
- This tests our limits and measured inputs. It does not show that MAI-SRCD searches better than other algorithms.

## How to run it fairly

1. Run the normal setting and the picked setting **on the same machines, in mixed order**. Machines 3 and 4 became slower during the last run, so old and new runs must not be compared directly.
2. Use the same scenarios for both: 1 (normal), 2 (more images), 5 (F1 to F6) and 6 (load jump). Leave out 3 and 4, because they test CPU sizes and the scanner.
3. In `lab/experiment.py`, `probes_in_a_row` is used both to go back **and** to measure recovery. Add a new setting for going back (3), used only in the 3-minute watch loop. Keep 5 for measuring, or the two settings are measured with different rulers.
4. Set memory to `1536Mi` and `rollout_timeout_s` to 30 only for the new version. Every run still starts from the normal old version.
5. Report every line of the table, also the wrong ones.
