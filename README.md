# RepoCue

RepoCue builds repository knowledge for a fixed coding agent at low cost. The agent, its model, its prompts and its tools are the same with and without RepoCue. Only the context supplied to the agent changes.

This repository holds the research code behind the course report "RepoCue: A Low-Cost, On-Demand Knowledge Base for Coding Agents". The agent in the experiments is mini-swe-agent 2.4.2 with gpt-5.6-terra, run through Pier on DeepSWE (113 tasks) and on a 51-task hard subset of SWE-bench Pro V2.

## The Three Layers

| Layer | Built | Built by | Model calls |
|---|---|---|---|
| Repository layer | once per repository revision, shared by every task on that revision | scripts and a container probe | none |
| Task layer (the brief) | once per task | a script selects files, the solver's model writes one page | one |
| Edit layer (notes) | when the agent first modifies a source file | three writers on the solver's model, one filter model | several per file |

The repository layer records run facts measured in the task container, rules that tests and CI enforce, the tests that cover each source file, call links, and sibling code. The brief is inserted into the agent's first prompt. The notes are written while the agent runs: a gateway between the agent and the model endpoint holds back the first command that changes a source file, has the notes written and filtered, and returns them to the agent.

## Status

This is research code. Files keep the names they had during the experiments (`reb_*`, `kb2_*`, `hold_*`); the tables below map them to the layers. Comments cite "docs N.NN", which are sections of a lab notebook that is not part of this repository.

The repository contains code only. It has no benchmark tasks, no trial output, no generated briefs or notes, and no keys. Notes of the edit layer are discarded when a run ends; storing them for later tasks is not implemented.

## Layout

Repository layer, all in `reb_obtain/`:

| File | What it builds |
|---|---|
| `common.py` | git plumbing on bare clones, task tables, the evidence record format |
| `families.py` | sibling files or directories, the file that registers them, the last commit that added a member |
| `constraints.py` | rules that existing tests, test configuration and CI enforce |
| `covering_tests.py` | for each source file, the test files that name it |
| `runcard_static.py` | test, lint and build commands read from the repository's configuration |
| `runcard_container.py`, `reb_probe.sh` | first container probe: whole-suite commands, run inside the task image with the network off |
| `runcard_probe2.py`, `runcard_probe2_records.py` | second container probe: narrow commands, cold and warm, turned into records by a fixed template |
| `pins.py` | what existing tests, doc examples and snapshots assert about a source file |
| `kb2_build.py` | the script-built store the edit layer indexes (run, pin, layout and convention records) |
| `kb3_lib.py` | the code units of each file (functions, methods, classes, tests) |
| `reb_bundle.py` | exports one task's evidence as a folder that can be searched with grep |

Task layer:

| File | Role |
|---|---|
| `reb_obtain/reb_author_v4.py` | the brief generator: selects files by the identifiers in the task statement, extracts evidence for them, makes one model call, renders the page |
| `reb_obtain/reb_author.py`, `select_taskpage.py`, `closeloop.py` | the model call, cost log and helpers the generator imports |
| `reb_obtain/reb_select.py`, `page_coverage.py` | optional: file selection by a model in place of the script |
| `reb_obtain/make_core_pages.py` | a reduced page used as one arm of the held-out run |

Edit layer:

| File | Role |
|---|---|
| `tools/reb_plugin_gateway.py` | the gateway between the agent and the model endpoint; one URL prefix per delivery mode |
| `reb_obtain/hold_notes2.py`, `hold_notes.py`, `file_notes.py` | the rule for "first change to a source file", the candidate rules, the packet the writers see |
| `reb_obtain/kb2_ondemand2.py`, `kb2_ondemand.py`, `kb2_ondemand_terra.py`, `kb2_view.py` | the script index, the three writers (calls, tests, siblings) and their two read-only views |
| `reb_obtain/opus_judge.py` | the filter that keeps 0 to 3 notes |
| `reb_obtain/oracle_notes.py` | notes for the upper-bound run, which gives every known missing fact |
| `reb_obtain/plugin_budget_guard.py` | pauses new trials when the day's spend reaches a limit |
| `reb_obtain/fastjudge_replay.py`, `file_triggers.py`, `store_hits.py`, `core_blocks.py`, `step_classes.py`, `hold_judge.py`, `traj_dump.py` | earlier delivery modes and trajectory parsing that the gateway imports |

Gateway modes used in the report: `pass` (nothing is added), `nhold3h` (notes at the first change to a source file), `nhold3` (the same, plus notes appended at later first changes), `nholdo` (the upper-bound run).

Runs and analysis:

| File | Role |
|---|---|
| `reb_obtain/run_pilot_deepswe.sh` | one Pier run per task, with or without the brief |
| `reb_obtain/run_plugin_deepswe.sh`, `run_plugin_notes.sh`, `run_plugin_newset.sh` | the same through the gateway |
| `reb_obtain/run_heldout63.sh`, `run_v4_pages.sh` | the held-out run and a brief-writing batch, kept as examples |
| `analysis/report/collect_cost_table.py` | pass counts and cost per method from graded trials |
| `reb_obtain/reuse_potential.py`, `analysis/report/locality.py` | how much code two tasks on one repository share; change locality of commit streams |
| `reb_obtain/heldout_tally.py` | tally and validity scan of the held-out run |
| `reb_obtain/kb2_ondemand3.py`, `kb2_ondemand4.py`, `kb2_first.py`, `step_reread.py` | offline tests of writer variants; the reuse analysis imports them |
| `analysis/demand/gold_hunks.py`, `clone_deepswe_repos.sh` | path classes for test and doc files; clones of the task repositories |

## Requirements

- Python 3.10 or later. The scripts use the standard library only.
- git and docker.
- A checkout of the DeepSWE harness with its `tasks/` folder and Pier installed in `.venv-pier`. Pier installs mini-swe-agent 2.4.2 inside each task container.
- An OpenAI-compatible Responses endpoint for gpt-5.6-terra (solver, brief writer, note writers).
- For the edit layer: the Claude Code command line (`claude`), which `opus_judge.py` calls in print mode with Claude Opus 5.5.
- Optional: a key for the gpt-6-luna decisions API (`reb_select.py` and the early gateway modes).

## Configuration

Locations are set with environment variables, defined in `reb_obtain/rc_paths.py`.

| Variable | Meaning | Default |
|---|---|---|
| `REPOCUE_HOME` | holds `runs/reb_pilot` (trial folders, logs, gateway state) and `configs/` | the repository root |
| `REPOCUE_DATA` | task tables, repository clones, every `out/` folder | `$REPOCUE_HOME/data` |
| `DEEPSWE_HOME` | the DeepSWE harness checkout | `~/baselines/deep-swe` |
| `REPOCUE_AZURE_BASE` | the model endpoint, ending in `/openai/v1` | a placeholder |

Keys are read from files that git ignores:

- `configs/luna.yaml`: the scripts read one line of the form `api_key: VALUE`, with the value unquoted. See `configs/luna.yaml.example`.
- `configs/openai_decision.txt`: one line with the decisions API key. See `configs/openai_decision.txt.example`.
- `runs/reb_pilot/plugin_gateway/token.txt`: a random string you create. The run script gives it to the agent as its API key; the gateway checks it and uses the real key upstream, so the key never enters a task container.

`reb_author.py` and `run_pilot_deepswe.sh` default to a local OpenAI-compatible proxy that is not included. Set `REB_AUTHOR_BASE` and `PILOT_API_BASE` to your endpoint.

## Data Layout

Under `$REPOCUE_DATA`:

- `out/deepswe_tasks_base.json`: a list of rows `{"task", "repo_dir", "base", "image", "lang"}`, one per task.
- `repos/deepswe/<repo_dir>`: full clones of the task repositories (`analysis/demand/clone_deepswe_repos.sh`).
- `out/mini_2.4.2.yaml`: the stock `mini.yaml` of mini-swe-agent 2.4.2. The run script inserts the brief after the task text in its instance template.
- `pro_v2_tasks.jsonl` and `repos/pro_v2/` for SWE-bench Pro V2.

The scripts write their results under `out/`: `reb_static/`, `runcard_dyn/`, `runcard_dyn2/`, `runcard_probe2_records_v2.json`, `reb_kb2/`, `reb_pages_v4/`.

## Usage

Run every command from the repository root.

Repository layer (no model call):

```bash
python3 reb_obtain/families.py deepswe TASK
python3 reb_obtain/constraints.py deepswe TASK
python3 reb_obtain/covering_tests.py deepswe TASK
python3 reb_obtain/runcard_static.py deepswe TASK
python3 reb_obtain/runcard_container.py deepswe TASK
python3 reb_obtain/runcard_probe2.py TASK
python3 reb_obtain/runcard_probe2_records.py --v2
python3 reb_obtain/kb2_build.py TASKS.json
```

Task layer (one model call per task; the page goes to `out/reb_pages_v4/TASK.md`):

```bash
REB_AUTHOR_BASE=$REPOCUE_AZURE_BASE REB_AUTHOR_MODEL=gpt-5.6-terra python3 reb_obtain/reb_author_v4.py deepswe TASK
```

Runs without the edit layer:

```bash
export PILOT_MODEL=openai/gpt-5.6-terra PILOT_API_BASE=$REPOCUE_AZURE_BASE PILOT_TASKS=TASKS.json
export PILOT_PAGES_DIR=$REPOCUE_DATA/out/reb_pages_v4 PILOT_EXTRA_PKGS='["mcp","litellm==1.83.8","openai==2.24.0"]'
PILOT_TAG=none_ bash reb_obtain/run_pilot_deepswe.sh none 1    # no knowledge
PILOT_TAG=v4_   bash reb_obtain/run_pilot_deepswe.sh reb 1     # with the brief
```

Runs with the edit layer. Start the gateway first; it listens on the docker bridge because Pier's egress proxy allows only ports 80 and 443:

```bash
python3 tools/reb_plugin_gateway.py --port 443 --upstream $REPOCUE_AZURE_BASE
python3 reb_obtain/plugin_budget_guard.py 190
bash reb_obtain/run_plugin_notes.sh nhold3h 1 TASKS.json       # notes at the first change
bash reb_obtain/run_plugin_notes.sh nhold3 1 TASKS.json        # plus notes appended later
bash reb_obtain/run_plugin_notes.sh v4ctl 1 TASKS.json         # control: the brief only, same route
```

Tables of the report, from graded trials under `$REPOCUE_HOME/runs/reb_pilot` (no model call):

```bash
python3 analysis/report/collect_cost_table.py
python3 reb_obtain/reuse_potential.py scan deepswe && python3 reb_obtain/reuse_potential.py report deepswe
python3 analysis/report/locality.py deepswe
```

## Results in the Report

DeepSWE, 113 tasks, two runs per task (226 runs). Each method is compared with the no-knowledge runs collected in its own batch, because two batches of no-knowledge runs differ by 11 passing runs.

| Method | Construction cost (model) | Passing runs | No-knowledge runs of the same batch |
|---|---|---|---|
| RepoCue: repository layer and brief | $0.037 per task | 121 | 111 |
| CodeWiki | $12.13 per task | 109 | 100 |
| RepoGraph | no model calls | 108 | 100 |

None of these differences from the no-knowledge runs is significant in a paired sign test over tasks (p = 0.15, 0.20 and 0.54). On the 63 held-out tasks the brief passes 78 of 126 runs against 77 without it. The brief reduces the agent's steps by 9% and its command timeouts by 30% at the same solver cost. On the 23 tasks where the edit layer was studied (46 runs), the brief alone passes 22 runs, notes at the first change pass 22, and notes with later additions pass 23. The notes cost $0.34 and $0.92 per run, against $0.65 for the solver.

The RepoCue row sums three batches run on different dates (39, 63 and 11 tasks); the brief was never run on all 113 tasks in one batch.

## Not Included

- Benchmark tasks, repository clones, trial folders and generated pages.
- The baselines (CodeWiki, RepoGraph, Code-Anchor) and their run scripts.
- The local model proxy that some defaults point at.
