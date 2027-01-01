# User guide
Details for each feature of the assistant. To start the program, see [the README](../README.md#optional-local-ai-assistant).

## What you can ask
| Kind | Example |
|---|---|
| Totals | "How many units of Headphones did we sell in 2025?" |
| Groups | "monthly sales in 2025", "orders by region in Q3 2025" |
| Rankings | "top 5 products in the East by units in Q4 2025" |
| Changes | "Why did sales drop in Q4 2025 compared with Q3?" |
| Shares | "What share of sales came from each category in 2025?" |
| Follow-ups | After an answer: "only the West", "by product", "what about Q4 2025?" |
| Unclear questions | "recent sales": it asks which period you mean, and you reply "year" |

Write in your own words. If something is unclear, DataPilot asks you. It covers gross sales, orders, units, customers and average order value, by region, product, category or date. It refuses forecasts, changes to the data, and things that are not recorded, such as refunds.

Each answer shows how your question was read and the SQL behind it, with charts for sales by group, by month, shares and changes. You can download an HTML report, a JSON trace and each result as CSV. The page keeps your answers on this computer, until you delete them.

## A first look
With the page open:

1. Choose **Sales by region**. The total for Q3 2025 is $78,663.90, followed by all five regions and a chart.
2. Choose **Q1** beside the total. **Evidence and assumptions** opens at the query behind that figure, with its SQL.
3. Choose **A question it cannot answer**. Online orders are not recorded, so the page should ask or refuse instead of showing a wrong total.
4. Type "Delete all orders from 2024." Nothing is deleted, and no query runs.

To check the arithmetic by hand, change **Dataset** to the 10-order fixture and ask "Show gross sales by region for Q3 2025." The total is $450.00. [The data dictionary](DATA_DICTIONARY.md) lists the orders.

The same questions work in the terminal: `python3 -m datapilot ask "Show gross sales by region for Q3 2025."`

## Sales by region, product or category
Ask, for example, "Show gross sales by region for Q3 2025." The summary gives the total and the largest groups, and the HTML report adds a bar chart.

- **Checked:** the summary appears only if every known group is there once and the amounts add up exactly to a separately calculated total. Groups without sales are listed with $0.00.
- **Ties** are listed by name, and a tied lowest group is not named.
- **Limits:** lists of more than five groups are marked as partial in the summary, with all groups in the table. There is no chart for more than 24 groups.
- **Other shapes**, such as filters, top-N lists or several groups, use an ordinary query without this check.

## Sales by month or quarter
"Show monthly gross sales in 2025" is drawn as a line. A month without sales leaves a gap. If the data covers only part of a period, the answer says so, because such a period looks like a fall in sales.

## Shares of sales
Ask, for example, "What share of gross sales came from each region in Q3 2025?" You can group by region, product or category. Shares of units work in the same way. Shares and changes of **orders** are available by region only: one order can contain several products, so the parts would add up to more than the total.

- **The total** is always everything in the period, and it appears beside every percentage. Groups without sales are listed with zero.
- **Rounding** is to the nearest 0.01%, with halves rounded up. Shares may therefore add up to slightly more or less than 100%, and the report says so. The amounts always add up exactly.
- **No sales in the period** means no percentages, rather than 0%.
- **Not supported:** filters, top-N lists, several periods, customers and average order value, or a group's share of a change. DataPilot asks you to clarify instead of guessing.

## Your own data
```sh
python3 -m datapilot import sales.csv --name my-shop --currency GBP
python3 -m datapilot datasets
```

The file needs a header and one line for each product on an order. Reload the page to see the new dataset.

| Part | Needed | Names that are recognized, for example |
|---|---|---|
| `order` | yes | Invoice, Order ID |
| `date` | yes | Invoice Date, Order Date |
| `product` | yes | Product, Description |
| `quantity` | yes | Quantity, Qty |
| `price` | yes | Unit Price, Price. The price of **one** unit |
| `customer`, `region`, `category` | no | Customer ID, Country, Product Category |

- **Another header:** name it, for example `--column product="Article text"`. The command prints which columns it used, so check them.
- **Dates** may be 2025-03-31, 31/03/2025 or 03/31/2025. If a file could mean either of the last two, the import stops and asks for `--dates dmy` or `--dates mdy`.
- **Left out:** returns and cancellations (a quantity or price below zero), and lines that are incomplete or cannot be read. They are counted, and every answer shows the counts under "About this data".
- **Returns are not subtracted.** An order that was cancelled later still counts, because gross sales are before refunds.
- **Limits:** 2 million lines, 20,000 products, 200 regions and 200 categories. Currencies: USD, GBP, EUR, CAD and AUD, without conversion.
- **Where it is:** a copy in `.datapilot/datasets/` in the folder where you run the command. Delete the file there to remove the dataset. Set `DATAPILOT_HOME` to use another folder.
- **Your file's word for a region,** such as "country", works in questions. Answers call it region.
- **Long lists of products** are not sent to the model, only the product names in your question.

**A real example.** `python3 scripts/get_online_retail.py` downloads and imports "Online Retail II" as `online-retail`. Ask, for example, "Why did gross sales rise in Q3 2011 compared with Q2 2011?" [The data dictionary](DATA_DICTIONARY.md#online-retail) describes it.

## Follow-up questions
After an answer on the web page, a follow-up changes part of the question, and the rest stays.

| You ask | It is read as |
|---|---|
| "Show gross sales by region for Q3 2025." | |
| "by product" | Gross sales by product in Q3 2025 |
| "only the West" | The same, for the West |
| "what about Q4 2025?" | The same, in Q4 2025 |
| "top 3", "units instead", "as shares", "all regions", "compared with the previous quarter" | Also possible |

- **Use your own words,** and check the period and filters in the answer. A short "and Q4?" is enough.
- **If a follow-up fails,** the earlier answer still stands, and you can try another one. A conversation can have 10 answers.
- **Not in the terminal.**

## Earlier answers
The web page saves every answer in `.datapilot/history/`, with its report, trace and CSV files. They are listed under **Earlier answers**, also after a restart. An earlier answer shows what was found then, also if the data has changed.

- **Delete** one answer or all of them on the page. To save nothing, start with `web --no-history`.
- **Limit:** 500 answers or 500 MB. After that, the oldest are deleted.
- **Who can see them:** everyone who can open the page on this computer.

## CSV files
Every result has a CSV link on the page, and `ask --save FOLDER` writes the same files. Amounts are plain numbers with the currency in the header. The page shows at most 200 rows, and the CSV file has all of them. A name that a spreadsheet would run as a formula gets a `'` in front.

## Web page
**Insights** in the top bar opens the saved results of the sales analysis. It needs no model. There you can also download the Excel report. If it says that the results are out of date, run `.venv/bin/python -m analytics.export_insights` and reload the page.

`python3 -m datapilot web` starts a page at `http://127.0.0.1:8765/`. Press Ctrl+C to stop. Use `--port` for another port: 1024 to 65535 without leading zeros, or 0 for any free port.

1. Choose an example, or type a question and press Enter. Shift+Enter adds a line.
2. Read the summary. Each Q link opens the query behind a figure, with its result and SQL.
3. Download the report (HTML) or the full trace (JSON) of the result on screen.

- **Who reads your question:** the page names the model at the top and above the question. The page cannot change it, use a paid model or read an API key.
- **The analysis style** sets how many queries may run: several checked steps (agent mode) or one query (direct mode). It does not change who reads your question.
- **This computer only:** the page accepts no connections from other computers and no requests from other websites.
- **Downloads** of a new result belong to the browser that asked. They last one hour, for up to 50 results. After that, open the answer under [Earlier answers](#earlier-answers).
- **One question at a time:** a second question during an analysis gets a "try again" message. The page stops waiting after 135 seconds. The server may still be working then, also if you changed the dataset meanwhile.

It is a local demo without accounts or encryption, so do not make it public.

## Local language model
A model on your computer reads every question. No question leaves the computer.

```sh
bash scripts/local_model.sh setup     # once: downloads about 2.7 GB
bash scripts/local_model.sh serve     # leave it running; Ctrl+C stops it
```

In a second terminal, in the project folder, start the page:

```sh
PYTHONPATH=src python3 -m datapilot web
```

Open the address that it prints. Or ask in the terminal: `python3 -m datapilot ask "show gross sales of recent quarter"`.

| Part | Version | License |
|---|---|---|
| Model | `qwen3:4b` from the Ollama library, 4-bit (Q4_K_M), digest `359d7dd4bcda`. This is Qwen3-4B-Thinking-2507 | Apache 2.0 |
| Runtime | Ollama 0.40.22 for macOS | MIT |

- **Where it is:** everything is in `.cache/local-model/`. Delete that folder to remove it. Setup needs no administrator rights.
- **Speed:** a message usually takes 5 to 20 seconds on an Apple M2 with 16 GB of memory, and longer if the model needs a second attempt. The limit is 120 seconds.
- **If the model is not running or not installed,** there is no answer, and the page says which command to run.
- **Local only:** DataPilot connects only to this computer, and refuses to use Ollama if its cloud features are on. The setup script switches them off.

**Periods.** The model names a period, and DataPilot works out the dates.

| You write | Meaning |
|---|---|
| "recent quarter", "latest quarter" | The latest complete calendar quarter that the dataset covers, whatever today's date is. The answer shows its exact dates |
| "recent year", "latest year", "latest month" | The calendar year or month in which the dataset ends. If the data covers only part of it, the answer says so |
| "latest complete year", "latest full month" | The latest one that the data covers completely |
| "compared with the quarter before", "the previous year" | Exactly the quarter or year before the one you name |
| "the same quarter a year earlier", "the same quarter of 2024" | Exactly that quarter |
| "Q4 2025 compared with the year before" | You are asked whether you mean Q4 2024 or all of 2024 |
| "recent", without a unit | You are asked whether you mean the latest month, quarter or year |
| "this quarter", "last year", "last month" | You are asked whether you mean the latest one in the data, because these words depend on today's date |
| "last quarter of 2025" | October to December 2025 |
| "since 2025", "before 2025" | From or up to that date, within the dates that the data covers. The answer shows them |

**Conversations.** The model reads every question first. If something is unclear, the page shows its question and a reply box. Reply in your own words. The model then reads your first question, its own questions and all your replies again, and decides whether to ask for another detail, plan the analysis, or say that the data cannot answer.

| | |
|---|---|
| You ask | "recent sales" |
| It should ask | Which period do you mean? |
| You reply | "the newest year you have" |
| It should answer | Gross sales in 2025: $300,559.35 |

- **This may fail.** The model is small and may ask something that you already answered. If that happens, press **Start new question** and put all details in one question, such as "gross sales for Furniture in the West in 2025".
- **Who asks:** the page says "The model asks" or "DataPilot's own check asks". The second means that the model's plan did not fit your words, also not at a second attempt, so nothing was run.
- **See what was understood:** the page shows your question and every reply. The report and the trace also show what the model understood at each turn. This text is not verified. Behind each of your words it says which of your messages they come from.
- **Change your mind:** for example, reply "actually 2024, not 2025".
- **Start again:** press **Start new question**. Changing the question, the dataset or the analysis style also ends the conversation, and so does a refusal of the first question. After an answer you can [ask a follow-up](#follow-up-questions).
- **Limits:** 5 replies of up to 300 characters and 12 model requests for each question, and 30 minutes between replies. A failed reply counts too. If the conversation is too long for the model, DataPilot says so and leaves nothing out silently.
- **In the terminal** you can reply too, but not ask a follow-up after an answer.

![An answer after two replies](images/model-answers.png)

**Checks.** DataPilot compares the plan with your question and all your replies, and with what the model says that it understood. It does not run a plan that has other dates, compares with another earlier period than the one you asked for, leaves out a name such as "West", or lacks a requested measure, grouping or ranking. The model is then told what was wrong and may try once more. If that fails too, DataPilot asks you. One answer can show at most four figures, or one in direct mode, so it asks you to choose if you want more. It also asks about things that the data does not record, such as online orders. If the model asks again for a period or figure that you clearly gave, it must also try once more. Words that it does not know appear under "How the question was read".

**Several figures by group.** Name the group after each measure, or once for all of them:

| You write | What happens |
|---|---|
| "sales and orders by region" | Both by region |
| "sales by region and orders by category" | Each by its own group |
| "sales by region and overall orders" | Sales by region, and one figure for orders |
| "sales by region and orders", "total units and sales by region" | DataPilot asks, because you could mean two things |

It also asks about figures by year, week or day, because no tool groups by these.

**Shares, changes and rankings.** The answer must have the kind of figure that you ask for:

| You write | What the plan must contain |
|---|---|
| "share of sales by region" | Percentages of all gross sales, not only amounts |
| "compare sales in Q3 and Q4", "why did sales fall" | A comparison of two periods, not one combined total |
| "top 3 products by units" | Exactly that ranking: the right direction and number. If there are fewer, you see all of them |
| "sales by region in the most recent quarter", "rank regions by sales" | The whole list, not only its first entries |

DataPilot asks if you want shares or changes of customers or average order value, several rankings at once, the second or third best, or a share or change together with another measure.

These checks can only stop a plan. They use lists of words, so they miss some mistakes and turn away some good questions:

- **A condition that no list knows** does not stop the plan. Its words appear under "How the question was read", and the figures do not reflect them.
- **Different filters for different figures** in one question, such as "sales in the West and orders in the East", are not supported. You are asked instead.

SQL written by the model itself is marked as not verified, and it never counts as one of the figures you asked for. Check the period, filters and SQL before you rely on an answer.

## Using a paid or other language model
No provider is built in. Any endpoint implementing the compatible JSON chat-completions API (`/v1/chat/completions`) can be configured:

```sh
export DATAPILOT_BASE_URL=...   # https, or http for a model on this computer
export DATAPILOT_MODEL=...
export DATAPILOT_API_KEY=...    # only if the endpoint needs one
python3 -m datapilot ask "..." --planner llm
```

This sends the question, schema and the names of regions, products and categories to that endpoint, plus any SQL that needs correcting. Query results are not sent. It may cost money; a run makes at most three model calls. The current version was not tested with such a model; see [the results](RESULTS.md).

## Plans from a language model
A plan, and each step in it, has a fixed list of fields. If a model adds any other field, such as an unsupported filter or its own conclusion, the whole plan is rejected and no query runs. A reply must also be exactly one JSON object: text around it, a repeated field, or more than 10 assumptions of 300 characters makes it invalid. One Markdown code fence around the whole object is allowed. SQL corrections follow the same rules.

The report says how many items were refused, and the JSON trace keeps the first part of what was submitted.

## Scoring your own questions
Run the bundled development questions with `python3 -m datapilot evaluate --output runs/eval`. [The results page](RESULTS.md) lists the question sets and their scores.

You can score your own questions with `--cases FILE`, using the format of [`eval/cases.json`](../eval/cases.json). The file is treated as untrusted: its SQL runs through the same gateway as every other query. If any question or reference query is invalid, nothing is scored. Each question needs an `id` of up to 60 letters, digits, dots, underscores or hyphens, starting with a letter or digit. Limits are 1 MB and 200 questions per file, and per question 1,000 characters and 5 reference queries. Each reference query may have 10,000 characters and return 4 columns and 200 rows.
