"""A conversation: a question that waits for a detail, or an answer that a follow-up can change.

Only the server keeps it, and the browser sends only replies. The local model reads the question
with all its replies; see ``local_planner.py``. In rules mode ``followup.py`` reads a follow-up.
Nothing here interprets a reply or changes the question.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from datapilot.agent import Run, Turn
from datapilot.followup import Asked, answered
from datapilot.plan import Understanding

MAX_REPLIES = 5  # to one question, before it is answered
MAX_FOLLOW_UPS = 10  # answered ones, in one conversation
MAX_REPLY_CHARS = 300
MAX_MODEL_CALLS = 12  # for one question, with failed requests, second attempts and corrections of SQL
ANSWERED = "This was answered."


@dataclass(frozen=True)
class Conversation:
    conversation_id: str
    dataset_id: str
    mode: str
    question: str  # the first message, unchanged
    asked: str  # our last clarifying question
    asked_by: str
    understood: Understanding | None
    choices: tuple[str, ...] = ()
    used: float = 0.0
    turn: int = 1  # the number that the next reply must have
    turns: tuple[Turn, ...] = ()
    usage: tuple[tuple[str, int], ...] = ()
    first_turn: int = 1  # of the question that is open now; its limits count from here
    first_call: int = 0
    answers: int = 0
    answer_turns: tuple[Turn, ...] = ()  # the turns up to the latest answer
    earlier: Asked | None = None  # what that answer was about, in rules mode

    @property
    def model_calls(self) -> int:
        """Requests for the question that is open now."""
        return dict(self.usage).get("model_calls", 0) - self.first_call

    @property
    def follows(self) -> bool:
        """Whether the next reply is a follow-up to an answer."""
        return self.asked_by == "answer"

    @property
    def replies_left(self) -> int:
        """Every reply counts, also one that got no answer because the model failed."""
        return MAX_REPLIES - (self.turn - self.first_turn)

    @property
    def open(self) -> bool:
        return self.replies_left > 0 and self.model_calls < MAX_MODEL_CALLS

    def with_reply(self, text: str) -> tuple[Turn, ...]:
        return (*self.turns, Turn(self.asked, text.strip(), self.asked_by, self.understood))

    def after(self, run: Run, usage: dict[str, int], converses: bool = True) -> Conversation | None:
        """What can still be replied to after a reply was analyzed. A failure keeps all as it was."""
        spent = replace(self, turn=self.turn + 1, usage=tuple(usage.items()))
        if run.outcome == "answered":
            return spent.answered(run, converses)
        if run.outcome == "clarify" and converses:
            spent = replace(spent, asked=run.planner_message, asked_by=run.decided_by, understood=run.understood,
                            choices=run.ask.choices if run.ask else (), turns=run.conversation)
        elif run.outcome != "failed" or run.queries:
            if not self.answers:
                return None
            # The latest answer still stands, so another follow-up can be tried.
            spent = replace(spent, asked=ANSWERED, asked_by="answer", understood=None, choices=(),
                            turns=self.answer_turns)
        return spent if spent.open else None

    def answered(self, run: Run, converses: bool) -> Conversation | None:
        """The conversation after an answer: a follow-up may change what was asked."""
        earlier = None if converses else answered(run.queries)
        if self.answers > MAX_FOLLOW_UPS - 1 or not converses and earlier is None:
            return None
        return replace(
            self, asked=ANSWERED, asked_by="answer", understood=None, choices=(), turns=run.conversation,
            answer_turns=run.conversation, answers=self.answers + 1, earlier=earlier,
            first_turn=self.turn, first_call=dict(self.usage).get("model_calls", 0))


def add_usage(before: tuple[tuple[str, int], ...], used: dict[str, int]) -> dict[str, int]:
    earlier = dict(before)
    return {key: earlier.get(key, 0) + used.get(key, 0) for key in {**earlier, **used}}
