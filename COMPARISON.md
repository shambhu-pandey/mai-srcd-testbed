# Plan for the comparison

Written on 28 December 2026, before any run with the picked settings.

**The question:** are the settings that our method picked better than the normal settings, and do they do any harm?

**The prediction** is in [PREDICTION.md](PREDICTION.md). It was fixed before this test, and it says for each line what would prove it wrong. Do not change that file.

| Setting | Normal | Picked |
| --- | --- | --- |
| Memory of the app | 2 GiB | 1.5 GiB |
| How long Helm waits before it goes back by itself | 180 s | 30 s |
| Bad probes in a row before our script goes back | 5 | 3 |
| CPU, watch time, security gate and everything else | same | same |

**What runs:** the button **2 - Run the experiment** with the choice `compare`. It starts 5 separate GitHub machines. Each one does a practice run and then 32 runs:

| Scenario | On each machine, for each group of settings | In total, for each group |
| --- | --- | --- |
| 1. Normal release | 6 | 30 |
| 2. More and more images | 2 | 10 |
| 5. Planned failures F1 to F6 | 1 of each | 30 |
| 6. Load jump with a busy neighbour | 2 | 10 |

Scenarios 3 and 4 are left out, because they test CPU sizes and the scanner. The picked settings change neither.

## Rules

- **The two groups run in pairs.** The normal and the picked run of a pair follow each other on the same machine, and each group goes first in half of the pairs. In the last final test two machines became slower with time. Pairs make that fair for both groups.
- **Both groups are measured with the same ruler.** Recovered always means 5 good probes in a row. Only the number of bad probes that makes the script go back is different.
- **Only the new version gets the picked settings.** Every run starts from the same normal old version.
- **All other rules of [FINAL-RUNS.md](FINAL-RUNS.md) stay**, for example: one machine is one repeat for times, strange results are kept, and the practice run is never counted.
- **Every line of the prediction is reported**, also the wrong ones.
- **`compare-check` is only a try** of the code on one machine. Its numbers are never mixed into the results, and they do not change the settings or the prediction.

## What the paper must say

- F1 to F4 recover faster almost by definition, because Helm waits 30 s instead of 180 s. The real question is whether good releases still pass.
- All 378 combinations were tried when the settings were picked. So this test says nothing about whether MAI-SRCD searches better than other algorithms.
- 30 good releases out of 30 would only show that the true rate is probably above 89%.
- The stand-in model starts in a few seconds. For a real model, use the rule (3 times the slowest good start), not the number 30 s.
