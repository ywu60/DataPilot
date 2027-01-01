# How DataPilot works
This page describes what is built, not what is planned.

```mermaid
flowchart TB
 subgraph entry [Where questions come in]
  T[Terminal: ask]
  W[Web page: 127.0.0.1 only]
 end
 T --> AG
 W -->|checks address, origin, session and size| AG
 AG[agent.py: run the steps, record everything] --> PL
 PL{Planner}
 PL -->|default| LOC[Language model on this computer]
 LOC --> QC[periods.py, question_check.py: work out dates, compare the plan with the question]
 QC -->|does not fit, first time| LOC
 QC --> PC
 PL -.->|terminal only, must be configured| LLM[Language model]
 LLM -.-> PC[plan.py: strict check, at most 4 steps]
 PC -->|unclear or not possible| STOP[Ask or refuse: no query runs]
 PC -->|valid plan| G[gateway.py: allowed tables and functions, limits]
 G -->|not allowed| X[Stop]
 G --> D[(SQLite, read-only: synthetic or imported data)]
 D --> V[Built-in tools: check that parts add up to totals]
 V --> E[evidence.py: fixed sentences, each figure cited]
 E --> R[Summary, chart, tables, SQL, HTML report, JSON trace]
```

If the gateway reports invalid SQL from a language model, the model may correct it at most twice. A query that breaks a rule is not retried.

## Example
"Show gross sales by region for Q3 2025."

1. The model chooses the `sales_breakdown` tool for the third quarter of 2025, and the checks compare this with your words.
2. DataPilot writes two queries: the total (Q1) and the amount for each region (Q2). The gateway runs both.
3. The regions must all be there once and add up exactly to the total. If they do not, the run fails and shows no summary.
4. The summary is written with fixed sentences. Each figure links to Q1 or Q2.
5. The terminal, the web page, the report and the trace all show this one run.

## With the local model
1. **The model** gets the whole conversation: your question, the earlier questions and your replies, in order. It also gets the name and version of the dataset, its definitions, names and dates, and the list of tools. It sees no results.
2. **It decides** in a fixed JSON form. First it writes what your latest reply settles, and then what it understood from all messages: measures, periods, filters and groups. Then it asks one question, plans the steps, or says that the data cannot answer. The form does not allow a plan while something is marked as unclear.
3. **After the model:** the reply is checked strictly, and DataPilot works out the dates. The plan is compared with your own words in all messages and with what the model said that it understood. The checks can only stop a plan and ask. They never change it.
   With each message the model also gets the certain meaning of some words, such as "recent year" = 2025, "monthly" and "top 5".
4. **The model's own sentences** are checked before you see them. It has seen no results, so a text such as "There were 90 orders" is left out and kept only in the trace. Dates, "top 3" and an amount that you wrote yourself are allowed.
5. **A second attempt:** if the reply is not valid, its plan does not fit your words, or it asks again for what you clearly gave, the model gets its plan back with the problem and writes a new one. The same checks follow. If it fails again, DataPilot asks you and says what the data can show. It does not guess a plan.
6. **The rest is the same** as for every planner: gateway, checks and fixed sentences.

One message has at most four model requests and 120 seconds in total, and each question in a conversation has at most twelve requests. Each is counted before it is sent, also corrections of SQL. A failed request is not repeated.

## Follow-ups
After an answer, the server keeps the conversation open. Only the question goes on, never the result.

The model gets all messages, and a mark where an answer was given. The checks in `said.py` then treat a date, group or measure in a follow-up as a replacement, unless it says "also". The model gets older messages without the dates that the follow-up replaces, and the dates that count now. After "only the West", a plan that covers every region is stopped.

## Imported data
`importing.py` copies a CSV file into the same four tables, so every tool and check works unchanged. The file's text becomes values, never SQL. What was left out is stored with the dataset and shown with every answer. SQLite opens the copy for reading only, and queries get higher limits for time, work and rows, because all groups must be read to be added up.

## What the summary guarantees
Planners, including language models, never write the summary. DataPilot writes it with fixed sentences and takes each figure from a result it can cite.

| Query written by | What the summary says |
|---|---|
| DataPilot's own code | The metric, unit, period and filters. Highest, lowest and largest change are named only when the result is complete and there is no tie. Shares are stated only when the groups add up exactly to the total |
| A language model | The numbers of a one-row result, by column position, marked as not verified. Longer results appear as raw tables |

Text a planner is allowed to write, such as assumptions, is labelled "not verified". The summary never states a cause.

In the terminal, text from questions, models, databases and files cannot start a new line or send control codes. Hidden characters are shown as escapes such as `\n` or `\x1b`, and a backslash is shown as `\\`. SQL and raw results are marked with `|`. The JSON trace keeps the original text.

This guarantees where a figure came from. It does not guarantee that the planner chose the right query for your question, so check the stated period, filters and SQL.

## Safety limits
- **Reading only:** the gateway allows single `SELECT` statements on the known tables and a fixed list of functions. It limits time, work, memory and result size.
- **The web page** accepts connections from this computer only. It refuses requests from other websites and other sessions, and it has no field for SQL, files, models or keys. For a reply, the browser sends only the text, a random conversation number, the turn, the dataset and the analysis style. The server keeps the question itself, for one session, and accepts each turn once.
- **Saved answers** are files in a folder that only your user can open. The page reads them only by an id of a fixed form, and it deletes them only for a request from itself.
- **Not covered:** queries run inside the main process, and there are no accounts or encryption. This suits local data on your own computer. It is not a security certification, and the page must not be made public.
- **Why so strict:** a model can ignore its instructions, and questions, SQL and data can contain hostile text. So the limits are enforced in code and in the database, not in the prompt.

## Files
| File in `src/datapilot/` | Job |
|---|---|
| `gateway.py` | Runs untrusted SQL safely: allowed tables and functions only, with time, work, memory and size limits |
| `plan.py` | Defines plans and strictly checks any plan a model proposes |
| `compare.py` | Compares two periods overall and by region, product or category |
| `evidence.py` | Writes the summary from query results, using fixed wording and cited values |
| `agent.py` | Runs the steps in order and records everything |
| `local_planner.py`, `llm.py` | The planners: a model on this computer, and a configured model |
| `offline.py` | Finds dates, names and measures in text, for the checks. Also a planner with fixed rules that stands in for the model in automated tests. Users cannot choose it |
| `local_model.py` | The connection to the local model: this computer only, with limits on time and size |
| `periods.py` | Dates for the local model mode, such as the latest complete quarter or the latest year |
| `conversation.py` | Keeps a question that waits for a reply, with its limits |
| `said.py` | What your messages fix: dates, names, measures, corrections and a "yes" |
| `wording.py` | Finds results that the local model claims in its questions and reasons |
| `question_check.py` | Compares the local model's plan with your messages |
| `requested.py` | Finds which figures a question asks for: the measure, its groups, and whether it is an amount, a share, a change or a ranking |
| `grammar.py` | The sentences that the fixed rules for tests understand |
| `report.py` | Terminal and HTML output |
| `web.py`, `static/` | The local web page and its server |
| `share.py` | SQL for shares of gross sales, units and orders |
| `breakdown.py` | SQL and checks for gross sales by region, product or category |
| `measures.py` | The measures that can be compared or shared, and how they can be split |
| `followup.py` | Reads a follow-up with the fixed rules, for tests |
| `importing.py` | Turns a CSV file into a dataset |
| `history.py`, `storage.py` | Keep answers on this computer, and say where |
| `insights.py` | Shows the saved results of the analysis, and offers a fixed list of files |
| `export.py` | Writes a result as CSV |
| `display.py` | Makes untrusted text safe to print in a terminal |
| `evaluation.py` | Checks question files and scores planners against reference answers |

`src/datapilot/data/` holds two datasets. `retail-demo` is a seeded two-year dataset of 2,500 orders. `retail-fixture` is a 10-order dataset you can check by hand; see [the data dictionary](DATA_DICTIONARY.md).

## Design choices
| Choice | Reason | Cost |
|---|---|---|
| Planners never write the summary | A wrong or invented figure cannot come from a model's prose | The wording is plain and repetitive |
| The local model names periods and never calculates dates | A small model gets dates wrong, and "recent" must have one fixed meaning | Only the listed kinds of period work |
| A reply replaces only the unclear words, and the whole question is then checked again | Nothing that you asked for gets lost, and our own words never count as yours | Replies in unusual wording are asked about again |
| A plan must contain what the question names | A small model sometimes leaves out a condition | Word lists miss some mistakes and turn away some good questions |
| Standard library only | Nothing to install, and little to audit | The web server and charts are simple |
| SQLite | Every run starts from the same data, and nothing is installed | About a million lines were tested. No other database is supported |
