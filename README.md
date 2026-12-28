# mai-srcd-testbed

A small **research test bed**. It deploys a stand-in medical imaging service in a tiny Kubernetes
cluster, breaks it on purpose in six known ways, and records what happens.

> **Planned flaws.** This project creates insecure example files while it runs, to test a security
> scanner. They are scanned and thrown away, never installed or deployed. Do not copy settings from
> here into a real system. There is no patient data here: every image is made of random numbers.

## How to run it

1. Open the **Actions** tab.
2. Choose **2 - Run the experiment** on the left, then **Run workflow**.
3. Choose what to run, then press the green button:
   - `quick`: one normal release on one machine, about 10 minutes
   - `pilot`: every scenario on one machine, about 1 hour
   - `final`: the final test on 5 machines together, about 90 minutes. Read [FINAL-RUNS.md](FINAL-RUNS.md) first
   - `compare-check`: the normal and the picked settings, every scenario once on one machine, about 70 minutes
   - `compare`: the normal against the picked settings on 5 machines, about 2.5 hours. Read [COMPARISON.md](COMPARISON.md) first
4. When it finishes, open the run. The table of results is on its summary page, and the full logs are
   under **Artifacts** at the bottom.

## What happens in one run

```
start with a healthy old version
        |
build -> test -> scan -> security gate -> load -> deploy -> smoke test
                              |                      |
                     flaws found: STOP     not healthy: go back to the old version
                                                     |
                                     watch the new version for 3 minutes
```

During all of this, a script keeps sending images and a small probe every 2 seconds, so it knows
exactly when users would have noticed a problem.

## What each file does

| File | Job |
| --- | --- |
| `app/model.py` | The stand-in model: a real network type with random weights. Its answers have no medical meaning |
| `app/server.py` | The web service around the model, with the switches for planned failures |
| `app/test_server.py` | Quick checks before deployment |
| `app/Dockerfile`, `app/requirements.txt` | The recipe for the container, with fixed versions |
| `chart/` | Tells Kubernetes how to run the app: how much CPU and memory, and how to replace an old version |
| `lab/cluster.yaml`, `lab/monitoring.yaml` | The small cluster, and Prometheus, which measures CPU and memory |
| `lab/setup.sh` | Gets the machine ready |
| `lab/settings.json`, `lab/prices.json` | The numbers you may want to change |
| `lab/neighbour.yaml` | The busy neighbour of scenario 6 |
| `lab/traffic.py` | Sends images and notes how each request went |
| `lab/pipeline.py` | The pipeline shown above |
| `lab/truth.csv`, `lab/seeds.py` | The answer sheet of 16 planted flaws and 16 safe twins, and the script that makes them |
| `lab/experiment.py` | Runs everything in shuffled order and writes the logs |
| `lab/metrics.py` | Turns the logs into the metrics, and checks the prediction after a comparison |
| `COMPARISON.md`, `PREDICTION.md` | The rules of the comparison, and the prediction that was fixed before it |
| `.github/workflows/` | The two buttons in the Actions tab |

## The scenarios

| Scenario | What happens |
| --- | --- |
| 1 | A normal release |
| 2 | After the release, more and more images arrive: 50%, 80%, then 120% of the top speed |
| 3 | The app gets a smaller size: A or B in `lab/settings.json` |
| 4 | Planted security flaws, which the gate must block |
| 5 | A planned failure, F1 to F6 |
| 6 | The load jumps to 120% during the release, while a busy neighbour uses the same machine |

## The planned failures

| Fault | What goes wrong | Who should notice |
| --- | --- | --- |
| F1 | The container image is missing | Helm, before users see it |
| F2 | The app stops at start | Helm |
| F3 | The app never says it is ready | Helm |
| F4 | Far too little memory | Helm |
| F5 | Errors begin 60 seconds after start | Our smoke test or probe, after release |
| F6 | Every answer takes 4 times as long | Our smoke test or probe, after release |

## What counts as a failed change

This is the project's own definition, chosen by the project, not taken from a standard:

- A change **failed** if users already had the new version and it then had to be rolled back (F5, F6).
- A release that was stopped before users got it (F1 to F4) is **not** a failed change. It is counted
  separately, in the row "Stopped before users", so nothing is hidden.
- A change that the security gate blocks is also counted separately. It was never deployed.

The rate is failed changes divided by all changes that reached the deploy step.

## Limits

- Pilot numbers are for checking that the test bed works. They are not final results.
- Imaging speed is measured separately with the real model on a GPU. The stand-in's times are not
  medical imaging results.
- Costs are calculated from a cloud price list. No money is paid.
