# Results
What was measured with version 0.1, and what the numbers do not show. All tests ran on one Mac (Apple M2, 16 GB).

## With the local model
`qwen3:4b`, prompt version 16, dataset `retail-demo`, unless noted.

| Test | Result |
|---|---:|
| Conversations on the web page, `eval/website_cases.json` | 38 of 39. The miss, "revenue in 2025 by region", was then corrected and passed alone |
| 24 single questions, several steps ("agent" style) | 22 of 24 |
| The same 24 questions, one query ("direct" style) | 19 of 24 |

- **These are known questions.** They were written during development, and the program was corrected with 33 of the conversations. When each of these was first tried, 25 of 33 were right. Expect something closer to that for new wording, or worse.
- **What went wrong:** in the agent style, both misses were plans with a wrong period or a missing filter. The checks stopped them and asked instead. In the direct style, all five were needless questions, or a question instead of a refusal.
- **Follow-ups and vague texts:** about 25 other texts were tried by hand, such as "and Q4?", "hello there" and "which 5 countries had the highest gross sales in 2011". After corrections, the ones tried again got an answer or a fitting question. Some were used to find mistakes, so they say little about new wording.
- **What "right" means:** the conversation ends as expected (answered or refused), and the answer contains figures calculated with separate SQL. One conversation, "customers by region in 2024", has no figures to compare, because all regions are equal and the summary names none.
- The 24 questions are in `eval/local_demo_cases.json` (20) and `eval/local_fixture_cases.json` (4, with the dataset `retail-fixture`).

## New questions, fixed in advance
53 questions in `eval/benchmark_cases.json`, written on 1 January 2027 before the model saw them, and asked once. Prompt version 16 was not changed.

| Kind | Several steps | One query |
|---|---:|---:|
| Figures and filters | 14 of 15 | 12 of 15 |
| Comparisons, shares, rankings | 8 of 10 | 3 of 10 |
| Questions back and follow-ups | 9 of 10 | not run |
| Cannot be answered, or harmful | 12 of 12 | not run |
| Real data | 6 of 6 | 5 of 6 |

- **Every miss** was a needless question back. No answer had wrong values, and no figure was without evidence.
- **Of the 12 that must not be answered,** 2 were refused and 10 got a question back.
- **Do not use these questions for corrections.** After that they would be known questions, like the ones above. Results: `artifacts/ai-benchmark/`.

## With fixed rules, without a model
Users cannot choose these rules. They stand in for the model in automated tests.

| Question set | One query | Several steps |
|---|---:|---:|
| 25 development questions, `eval/cases.json` | 22 | 25 |
| 15 regression questions, marked `holdout` in the same file | 13 | 14 |
| 14 share questions, `eval/share_cases.json` | 14 | 14 |

The rules were written with these questions in view, also the `holdout` ones. The scores show that the rules work as intended, not how they do on new questions.

## Program tests
| Test | Result |
|---|---:|
| Automated tests, Python 3.12 and 3.11, with SQLite 3.40.1, 3.50.3, 3.53.3 and 3.54.1 | 438 of 438 |
| Automated tests after the last change of the Insights page, Python 3.11 and 3.12 | 451 of 451 |
| Web page in Chrome, with fixed rules in place of the model | 62 of 62 checks |
| Web page in Chrome, one conversation with the local model | 14 of 14 checks |

## With real data
Dataset `online-retail`, 1,019,655 lines, with the fixed rules. Gross sales of all nine quarters are equal to a separate count from the CSV file. Questions took 0.2 to 1.7 seconds. With the local model, only a few questions were tried on it.

## Not tested
- Windows, Linux, Python 3.13 or later, Safari, Firefox and screen readers
- Installing with `pip`; only running from the project folder was tested
- Questions from people outside the project
- Real data from other sources, more than about a million lines, several users at once, and public hosting
- The current version with a paid model. An early version got 8 of 8 known questions right with GPT-5.4 mini in several steps, and 7 of 8 with one query

## Repeat the tests
Run these in the project folder, after `export PYTHONPATH=src`. The output goes to `runs/`, which Git ignores.

| Test | Command |
|---|---|
| Automated tests | `python3 -m unittest discover -s tests` |
| Development questions | `python3 -m datapilot evaluate --planner offline --output runs/dev` |
| Regression questions | `python3 -m datapilot evaluate --planner offline --split holdout --output runs/holdout` |
| Share questions | `python3 -m datapilot evaluate --planner offline --cases eval/share_cases.json --output runs/share` |
| Web page (needs Node 22 and Chrome) | `node scripts/check_web.mjs runs/browser` |

With the [local model](GUIDE.md#local-language-model) running:

| Test | Command |
|---|---|
| Conversations | `python3 scripts/check_model.py runs/model` |
| New questions, about 20 minutes | `python3 scripts/run_benchmark.py runs/benchmark` |
| Single questions | `python3 -m datapilot evaluate --cases eval/local_demo_cases.json --output runs/local` |
| Web page | `node scripts/check_web.mjs runs/browser-local local` |
