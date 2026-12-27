# Plan for the final runs

Written on 27 December 2026, before any final run. Writing the rules down first stops us from choosing the numbers that look best.

**What runs:** the button **2 - Run the experiment** with the choice `final`. It starts 5 separate GitHub machines. Each one does a practice run and then these 21 runs, in its own mixed order:

| Scenario | On each machine | In total |
| --- | --- | --- |
| 1. Normal release | 6 | 30 |
| 2. More and more images: 50%, 80%, then 120% of the top speed | 2 | 10 |
| 3. Smaller size A (0.75 CPU, 1 GiB) and B (0.5 CPU, 1 GiB) | 2 of each | 20 |
| 4. Security scan of 16 planted flaws and 16 safe twins | 1 | 5 |
| 5. Planned failures F1 to F6 | 1 of each | 30 |
| 6. Load jump to 120% with a busy neighbour | 2 | 10 |

## Rules

- **One machine is one repeat for times.** Each machine first gives one number, its middle value. We report the middle of the 5 numbers, with the lowest and the highest.
- **Success and failure rates** count all runs, with a 95% interval. Runs on the same machine are not fully independent, and the paper must say so.
- **Planted flaws count once.** Five machines scanning the same 16 flaws is still 16 flaws, not 80.
- **The practice run is never counted**, because the first run is slower. It stays in the logs.
- **Strange results are kept.** A machine is replaced only if its job stopped or its table says that runs broke. If so, the whole final test is run again, and the paper mentions it.
- **Pilot runs are not mixed** into the final results.
- **Nothing changes between the machines.** The table shows a warning if the tool versions differ.

## Our own definitions

- **Top speed** is 1 divided by the time for one image when nothing else runs. The probes are part of the load: at 50% load, images and probes together keep the app busy half of the time.
- **Too slow** means that 5 probes in a row take longer than 3 times the time for one image.
- **A failed change** is one that users already had when it broke. Releases stopped earlier are counted separately.
- **Scenario 2** does not go back to the old version, because the old version would be just as overloaded.
- **Scenario 6** can roll back a version that has no fault, because the script cannot tell a slow version from a busy machine. That is a result, not a mistake.

## What the paper must say

- The model is a stand-in with random weights. Its times are not medical imaging results.
- Pipeline time does not include a full build. Most parts of the container are already prepared, so the build step takes about 1 second.
- F1 to F4 recover after about 180 seconds mainly because we told Helm to wait 180 seconds.
- Trivy's score comes from 16 well-known flaws.
- Costs are calculated from a price list. Nobody paid.
- These runs test one fixed group of settings. They do not compare algorithms yet.

## Changed after the pilots

- Scenario 3 first planned 0.5 and 0.25 CPU. In a test, 0.5 CPU was already too slow, so 0.25 would teach us nothing new. We use 0.75 and 0.5.
- In scenario 6 the neighbour reserves 0.75 CPU instead of 1. With 1, the new version had no room to start.
- The top speed is measured in a simpler way, because the old way gave "50% load" a different meaning on different machines.
