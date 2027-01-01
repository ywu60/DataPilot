"""Render a run as terminal text or as a self-contained HTML page."""

from __future__ import annotations

import html
from typing import Any

from datapilot.agent import Run
from datapilot.display import block, field, visible
from datapilot.evidence import format_value, title
from datapilot.measures import compared
from datapilot.plan import ComparisonMeaning, MetricMeaning, QueryRecord
from datapilot.requested import NAMES
from datapilot.said import quoted

_MAX_BARS = 24
_MAX_POINTS = 60
_SHOWN_ROWS = 200  # in a table; the CSV file and the trace have all
_OUTCOMES = {
    "answered": "Answered",
    "clarify": "Needs clarification",
    "refused": "Cannot answer",
    "rejected": "Blocked by query policy",
    "failed": "Failed",
}
_PLANNER_MESSAGE = {
    "clarify": "The planner asks",
    "refused": "Reason given by the planner (not verified)",
}
_OWN_MESSAGE = {"clarify": "DataPilot's own check asks", "refused": "DataPilot's own check"}
_PLANNER_NOTE = "Planner's description (not verified)"
_RAW_NOTE = "The planner chose these column names. Values are raw, with no verified units."
_READING = "How the question was read"
_UNDERSTOOD = "What the model understood (not verified)"
_CAUTION = "These figures show where the change happened. They do not show why."


def escape(value: object) -> str:
    """Make untrusted text safe in HTML, with hidden characters made visible."""
    return html.escape(visible(value))


def _speaker(run: Run) -> str:
    """Our own checks and the planner must not be mistaken for each other."""
    if run.decided_by == "check":
        return _OWN_MESSAGE[run.outcome]
    return "The model asks" if run.decided_by == "model" and run.outcome == "clarify" else _PLANNER_MESSAGE[run.outcome]


def _is_comparison(run: Run) -> bool:
    return any(isinstance(record.meaning, ComparisonMeaning) for record in run.queries)


def render_text(run: Run, show_sql: bool = False) -> str:
    """Plain text for a terminal. Only this function may start a new line."""
    lines = [f"{_OUTCOMES[run.outcome]}: {field(run.question)}"]
    if run.message:
        lines += ["", field(run.message)]
    if run.planner_message:
        lines += ["", f"{_speaker(run)}: {field(run.planner_message)}"]
    if run.claims:
        lines.append("")
        for claim in run.claims:
            sources = ", ".join(dict.fromkeys(c.query_id for c in claim.evidence))
            lines.append(f"- {field(claim.text)} [{sources}]")
        if _is_comparison(run):
            lines += ["", _CAUTION]
    if run.interpretation:
        lines += ["", _READING, *(f"- {field(note)}" for note in run.interpretation)]
    for record in run.queries:
        lines += ["", f"{record.query_id}  {field(title(record))}"]
        if record.note:
            lines.append(f"  {_PLANNER_NOTE}: {field(record.note)}")
        if record.meaning is None and record.status == "ok":
            lines.append(f"  {_RAW_NOTE}")
        if show_sql:
            lines += ["  SQL:", *block(record.sql)]
            lines += [
                f"  parameter {field(name)} = {field(value)}"
                for name, value in record.params.items()
            ]
        lines += _text_table(record) if record.status == "ok" else [
            f"  Error: {field(record.error)}"
        ]
    for heading, notes in _notes(run):
        if notes:
            # A planner's note must not look like one of our own bullets.
            label = "Not verified: " if notes is run.assumptions or heading == _UNDERSTOOD else ""
            lines += ["", heading, *(f"- {label}{field(note)}" for note in notes)]
    return "\n".join(lines)


def _notes(run: Run) -> list[tuple[str, Any]]:
    left_out = len(run.rejected_material)
    return [
        ("Limitations", run.limitations),
        ("About this data", run.data_notes),
        (_UNDERSTOOD, understanding(run)),
        ("Assumptions made by the planner (not verified)", run.assumptions),
        ("Checks", run.checks),
        ("Planner text left out",
         [f"{left_out} item(s) were not used; the JSON trace lists them with reasons."]
         if left_out else []),
    ]


def _text_table(record: QueryRecord) -> list[str]:
    table = [[field(_heading(record, c)) for c in record.columns]] + [
        [field(format_value(record, c, v)) for c, v in zip(record.columns, row)] for row in record.rows[:_SHOWN_ROWS]
    ]
    widths = [max(len(row[i]) for row in table) for i in range(len(record.columns))]
    numeric = [_is_numeric(record, i) for i in range(len(record.columns))]
    # Raw results are marked like SQL, because a planner chose their text and names.
    margin = "  " if record.meaning else "  | "
    lines = [
        margin + "  ".join(
            cell.rjust(width) if right else cell.ljust(width)
            for cell, width, right in zip(row, widths, numeric)
        ).rstrip()
        for row in table
    ]
    if record.truncated:
        lines.append("  (more rows not shown)")
    elif len(record.rows) > _SHOWN_ROWS:
        lines.append(f"  ({len(record.rows) - _SHOWN_ROWS:,} more rows, which --save writes to a CSV file)")
    return lines


def _heading(record: QueryRecord, column: str) -> str:
    if record.meaning is None:
        return column
    if column.endswith("_bps"):
        column = f"{column.removesuffix('_bps')} %"
    return column.removesuffix("_cents").replace("_", " ")


def _is_numeric(record: QueryRecord, index: int) -> bool:
    values = [row[index] for row in record.rows if row[index] is not None]
    return bool(values) and all(isinstance(v, (int, float)) for v in values)


def chart_svg(record: QueryRecord, compact: bool = False) -> str:
    """A line for months or quarters, bars for another labelled result, or an empty string if none fits.

    ``compact`` is the same chart for a narrow screen.
    """
    if record.status == "ok" and not record.truncated and _is_series(record):
        return _line_svg(record, compact)
    if record.status != "ok" or not 2 <= len(record.rows) <= _MAX_BARS or record.truncated:
        return ""
    if _is_numeric(record, 0):
        return ""
    numeric = [i for i in range(1, len(record.columns)) if _is_numeric(record, i)]
    if not numeric:
        return ""
    if isinstance(record.meaning, ComparisonMeaning):
        value_index = record.columns.index(compared(record.meaning.metric)[2])
    else:
        value_index = numeric[0]
    column = record.columns[value_index]
    label_indexes = [i for i in range(value_index) if i not in numeric]
    bars = [
        (" / ".join(str(row[i]) for i in label_indexes), row[value_index] or 0)
        for row in record.rows
    ]

    label_width, plot_width, value_width, row_height, bar_height = 190, 380, 110, 28, 16
    if compact:
        label_width, plot_width, value_width = 112, 110, 96
    low, high = min(0, *(v for _, v in bars)), max(0, *(v for _, v in bars))
    # Labels sit at the bar tips, so leave room on the left when bars can go that way.
    left = label_width + (value_width if low < 0 else 0)
    scale = plot_width / ((high - low) or 1)
    zero = left + -low * scale
    width, height = left + plot_width + value_width, row_height * len(bars) + 8
    name = f"{title(record)}: {_heading(record, column)}"
    css = ' class="compact"' if compact else ""
    parts = [
        f'<svg{css} viewBox="0 0 {width} {height}" role="img" aria-label="{escape(name)}">',
        f"<title>{escape(name)}</title>",
    ]
    for position, (label, value) in enumerate(bars):
        top = 4 + position * row_height
        middle = top + row_height / 2
        length = abs(value) * scale
        shown = format_value(record, column, value)
        parts.append(f"<g><title>{escape(label)}: {escape(shown)}</title>")
        parts.append(f'<rect class="hit" x="0" y="{top}" width="{width}" height="{row_height}"/>')
        parts.append(
            f'<text x="{label_width - 10}" y="{middle}" class="label" text-anchor="end">'
            f"{escape(_shorten(label, 14 if compact else 26))}</text>"
        )
        if length:
            parts.append(
                f'<path class="{"down" if value < 0 else "up"}" '
                f'd="{_bar_path(zero, middle - bar_height / 2, length, bar_height, value < 0)}"/>'
            )
        tip, anchor = (zero - length - 6, "end") if value < 0 else (zero + length + 6, "start")
        parts.append(
            f'<text x="{tip:.1f}" y="{middle}" class="value" text-anchor="{anchor}">'
            f"{escape(shown)}</text></g>"
        )
    parts.append(f'<line class="axis" x1="{zero:.1f}" x2="{zero:.1f}" y1="0" y2="{height}"/></svg>')
    return "".join(parts)


def _is_series(record: QueryRecord) -> bool:
    """Whether the rows are one measure by month or by quarter, in order."""
    meaning = record.meaning
    return (
        isinstance(meaning, MetricMeaning) and not meaning.ranked and meaning.groups in (("month",), ("quarter",))
        and record.columns == (*meaning.groups, meaning.metric) and 3 <= len(record.rows) <= _MAX_POINTS
        and all(isinstance(value, (int, float)) for _, value in record.rows)
    )


def _step_number(label: str) -> int:
    """Count months or quarters, so that one without sales leaves a gap. "2025-Q3" or "2025-07"."""
    year, part = label.split("-")
    return int(year) * 4 + int(part[1]) if part[0] == "Q" else int(year) * 12 + int(part)


def _line_svg(record: QueryRecord, compact: bool) -> str:
    column = record.columns[1]
    points = [(_step_number(label), label, value) for label, value in record.rows]
    first, last = points[0][0], points[-1][0]
    width, height, left, right, top, bottom = (340, 220, 10, 14, 26, 26) if compact else (680, 260, 10, 20, 26, 28)
    high = max(value for _, _, value in points) or 1
    plot_width, plot_height = width - left - right, height - top - bottom
    inset = 34  # room for the labels of the first and last point

    def x(step: int) -> float:
        return left + inset + (step - first) * (plot_width - 2 * inset) / (last - first)

    def y(value: float) -> float:
        return top + plot_height * (1 - value / high)

    name = f"{title(record)}: {_heading(record, column)}"
    parts = [
        f'<svg class="line{" compact" if compact else ""}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(name)}">',
        f"<title>{escape(name)}</title>",
        *(f'<line class="grid" x1="{left}" x2="{width - right}" y1="{y(high * part):.1f}" y2="{y(high * part):.1f}"/>'
          for part in (0.5, 1)),
        f'<line class="axis" x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>',
    ]
    path = "".join(
        f"{'L' if i and points[i - 1][0] == step - 1 else 'M'}{x(step):.1f} {y(value):.1f}"
        for i, (step, _, value) in enumerate(points))
    parts.append(f'<path class="series" d="{path}"/>')
    values = [value for _, _, value in points]
    labelled = {values.index(max(values)), values.index(min(values))}
    every = -(-len(points) // (5 if compact else 9))  # not every month has room for its name
    slot = (plot_width - 2 * inset) / (last - first)
    for i, (step, label, value) in enumerate(points):
        shown = format_value(record, column, value)
        parts.append(f"<g><title>{escape(label)}: {escape(shown)}</title>")
        parts.append(f'<rect class="hit" x="{x(step) - slot / 2:.1f}" y="{top}" width="{slot:.1f}" height="{plot_height}"/>')
        parts.append(f'<circle class="point" cx="{x(step):.1f}" cy="{y(value):.1f}" r="4"/>')
        if i in labelled:
            above = y(value) - 13 if value == max(values) or y(value) + 24 > y(0) else y(value) + 15
            parts.append(f'<text class="value" x="{x(step):.1f}" y="{above:.1f}" text-anchor="middle">{escape(shown)}</text>')
        if i % every == 0:
            parts.append(f'<text class="label" x="{x(step):.1f}" y="{height - 10}" text-anchor="middle">{escape(label)}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


def _shorten(label: str, length: int) -> str:
    return label if len(label) <= length else label[: length - 1] + "…"


def _bar_path(zero: float, top: float, length: float, height: float, leftward: bool) -> str:
    """A bar that is square at the baseline and rounded at its tip."""
    radius = min(4.0, length)
    sign = -1 if leftward else 1
    sweep = 0 if leftward else 1
    flat = sign * (length - radius)
    curve = sign * radius
    return (
        f"M{zero:.1f} {top:.1f}h{flat:.1f}"
        f"a{radius:.1f} {radius:.1f} 0 0 {sweep} {curve:.1f} {radius:.1f}"
        f"v{height - 2 * radius:.1f}"
        f"a{radius:.1f} {radius:.1f} 0 0 {sweep} {-curve:.1f} {radius:.1f}"
        f"H{zero:.1f}z"
    )


_STYLE = """
:root { color-scheme: light; --surface: #ffffff; --ink: #191919; --muted: #666666;
  --rule: #e3e3e3; --up: #257de0; --down: #ec4647; }
@media (prefers-color-scheme: dark) { :root { color-scheme: dark; --surface: #191919;
  --ink: #efefef; --muted: #9c9c9c; --rule: #383838; --up: #338ced; --down: #eb6263; } }
body { margin: 0; background: var(--surface); color: var(--ink);
  font: 16px/1.5 system-ui, sans-serif; }
main { max-width: 800px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 1.5rem; line-height: 1.3; margin: 4px 0 16px; text-wrap: balance; }
h2 { font-size: 1.1rem; margin: 40px 0 8px; }
p, li { max-width: 68ch; }
.muted { color: var(--muted); font-size: .875rem; }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; font-size: .875rem; font-variant-numeric: tabular-nums; }
th, td { padding: 6px 16px 6px 0; border-bottom: 1px solid var(--rule); text-align: left; }
th { color: var(--muted); font-weight: 500; }
.number { text-align: right; }
pre { overflow-x: auto; font-size: .8125rem; padding: 12px; border: 1px solid var(--rule); }
summary { cursor: pointer; color: var(--muted); font-size: .875rem; margin: 8px 0; }
svg { width: 100%; min-width: 560px; height: auto; display: block; margin: 12px 0; }
svg text { font-size: 13px; dominant-baseline: central; fill: var(--ink); }
svg .value { font-variant-numeric: tabular-nums; }
svg .up { fill: var(--up); } svg .down { fill: var(--down); }
svg .hit { fill: transparent; } svg g:hover .hit { fill: var(--rule); opacity: .5; }
svg .axis { stroke: var(--muted); stroke-width: 1; }
svg .grid { stroke: var(--rule); stroke-width: 1; }
svg .series { fill: none; stroke: var(--up); stroke-width: 2; stroke-linejoin: round; }
svg .point { fill: var(--up); stroke: var(--surface); stroke-width: 2; }
a { color: inherit; }
"""


def render_html(run: Run) -> str:
    """A page with the answer, evidence, charts and SQL. All run text is escaped."""
    parts = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<meta http-equiv=\"Content-Security-Policy\" "
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        f"<title>DataPilot: {escape(run.question)}</title><style>{_STYLE}</style></head><body><main>",
        f'<div class="muted">{escape(_OUTCOMES[run.outcome])}</div>',
        f"<h1>{escape(run.question)}</h1>",
    ]
    if run.conversation:
        parts.append(_html_conversation(run))
    parts.append(_html_answer(run))
    for record in run.queries:
        parts.append(_html_query(record))
    parts.extend(_html_notes(heading, notes) for heading, notes in _notes(run))
    parts.append(_html_origin(run))
    parts.append("</main></body></html>")
    return "".join(parts)


def render_fragment(run: Run) -> str:
    """The same answer, results and evidence for the web interface, without a page around them.

    One-row results that the summary cites start out folded away.
    """
    cited = {source.query_id for claim in run.claims for source in claim.evidence}
    folded = [r for r in run.queries if r.query_id in cited and r.meaning and len(r.rows) == 1]
    notes = {heading: _html_notes(heading, items) for heading, items in _notes(run)}
    limitations = notes.pop("Limitations") + notes.pop("About this data")
    evidence = "".join([*map(_html_query, folded), *notes.values()])
    parts = [
        f'<p class="outcome {run.outcome}">{_OUTCOMES[run.outcome]}</p>',
        f'<h2 class="question">{escape(run.question)}</h2>',
        _html_answer(run),
        limitations,
        *(_html_query(record, True) for record in run.queries if record not in folded),
    ]
    if run.conversation:
        parts.insert(2, _html_conversation(run))
    if evidence:
        parts.append(
            f"<details class=\"evidence\"><summary>Evidence and assumptions</summary>{evidence}</details>"
        )
    parts.append(_html_origin(run))
    return "".join(parts)


_ASKED_BY = {"model": "The model asked", "check": "DataPilot's own check asked"}


def _html_conversation(run: Run) -> str:
    """Every question that was asked and every reply, in order and unchanged."""
    turns = "".join(
        f"<li>DataPilot answered.<br>You then asked: <strong>{escape(turn.reply)}</strong></li>"
        if turn.asked_by == "answer" else
        f"<li>{_ASKED_BY.get(turn.asked_by, 'DataPilot asked')}: {escape(turn.asked)}<br>"
        f"You replied: <strong>{escape(turn.reply)}</strong></li>"
        for turn in run.conversation
    )
    calls = run.conversation_usage.get("model_calls", 0)
    requests = f'<p class="muted">Model requests in this conversation: {calls}</p>' if calls else ""
    return f'<div class="conversation"><ol>{turns}</ol>{requests}</div>'


def understanding(run: Run) -> list[str]:
    """What the model says that it understood, one line for each part."""
    found = run.understood
    if found is None:
        return []
    messages = (run.question, *(turn.reply for turn in run.conversation))
    lines = [f"Request: {found.reading}"] if found.reading else []
    for name, terms in (("Figure", found.measures), ("Period", found.periods), ("Split by", found.groups)):
        lines += [f"{name}: “{term.words}”{_source(term.words, messages)} means "
                  f"{_MEANS.get(term.means, term.means).replace('_', ' ')}" for term in terms]
    if found.filters:
        lines.append(f"Only: {', '.join(found.filters)}")
    if found.cannot_cover:
        lines.append(f"Not in the data: {found.cannot_cover}")
    lines += [f"Settled by your latest reply: {term.means}, “{term.words}”" for term in found.settled]
    if found.missing and found.missing != "none":
        lines.append(f"Missing detail: {found.missing}")
    return lines


def _source(words: str, messages: tuple[str, ...]) -> str:
    """The last message that has these words, so that a reader can check them. Our own search, not the model's."""
    if len(messages) < 2:
        return ""
    found = [i for i, message in enumerate(messages) if quoted(words, (message,))]
    if not found:
        return " (not your exact words)"
    return f" (your reply {found[-1]})" if found[-1] else " (your first message)"


_MEANS = {**NAMES, "unclear": "something that is not clear yet", "not_recorded": "something that is not recorded"}


def _html_answer(run: Run) -> str:
    parts = []
    if run.message:
        parts.append(f"<p>{escape(run.message)}</p>")
    if run.planner_message:
        parts.append(f"<p>{_speaker(run)}: {escape(run.planner_message)}</p>")
    if run.claims:
        parts.append("<ul>")
        for claim in run.claims:
            links = " ".join(
                f'<a href="#{query_id}">{query_id}</a>'
                for query_id in dict.fromkeys(c.query_id for c in claim.evidence)
            )
            parts.append(f'<li>{escape(claim.text)} <span class="muted">{links}</span></li>')
        parts.append("</ul>")
        if _is_comparison(run):
            parts.append(f'<p class="muted">{_CAUTION}</p>')
    parts.append(_html_notes(_READING, run.interpretation))
    return "".join(parts)


def _html_origin(run: Run) -> str:
    return (
        f'<p class="muted">{"Synthetic" if run.synthetic else "Imported"} dataset {escape(run.dataset_id)} {escape(run.dataset_version)}'
        f" · planner {escape(run.planner)}, {escape(run.mode)} mode · run {escape(run.run_id)}"
        f" · {run.elapsed_ms:,.0f} ms</p>"
    )


def _html_query(record: QueryRecord, for_web: bool = False) -> str:
    parts = [f'<section id="{record.query_id}"><h2>{record.query_id}: {escape(title(record))}</h2>']
    if record.note:
        parts.append(f'<p class="muted">{_PLANNER_NOTE}: {escape(record.note)}</p>')
    if record.status != "ok":
        parts.append(f"<p>{escape(record.error)}</p>")
    else:
        if record.meaning is None:
            parts.append(f'<p class="muted">{_RAW_NOTE}</p>')
        charts = chart_svg(record) + (chart_svg(record, compact=True) if for_web else "")
        parts.append(f'<div class="scroll">{charts}{_html_table(record)}</div>')
        if record.truncated:
            parts.append('<p class="muted">More rows exist than are shown.</p>')
        elif len(record.rows) > _SHOWN_ROWS:
            parts.append(f'<p class="muted">The first {_SHOWN_ROWS} of {len(record.rows):,} rows are shown. '
                         'The CSV file and the trace have all of them.</p>')
    params = "".join(f"\n-- :{name} = {value}" for name, value in record.params.items())
    parts.append(f"<details><summary>SQL</summary><pre>{escape(record.sql + params)}</pre></details>")
    parts.append("</section>")
    return "".join(parts)


def _html_table(record: QueryRecord) -> str:
    classes = [
        ' class="number"' if _is_numeric(record, i) else "" for i in range(len(record.columns))
    ]

    def cells(tag: str, values: list[Any]) -> str:
        return "".join(
            f"<{tag}{css}>{escape(value)}</{tag}>" for css, value in zip(classes, values)
        )

    head = cells("th", [_heading(record, column) for column in record.columns])
    body = "".join(
        f"<tr>{cells('td', [format_value(record, c, v) for c, v in zip(record.columns, row)])}</tr>"
        for row in record.rows[:_SHOWN_ROWS]
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _html_notes(heading: str, notes: Any) -> str:
    if not notes:
        return ""
    items = "".join(f"<li>{escape(note)}</li>" for note in notes)
    return f"<h2>{heading}</h2><ul>{items}</ul>"
