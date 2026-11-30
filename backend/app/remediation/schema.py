"""What the model must return when proposing a fix."""

from typing import Literal

from pydantic import BaseModel, Field


class Edit(BaseModel):
    file: str = Field(description="path of the file to change, exactly as given")
    search: str = Field(
        description="exact existing lines to replace, copied verbatim from the file (3-15 lines)"
    )
    replace: str = Field(description="the new lines that replace `search`")


class FixProposal(BaseModel):
    summary: str = Field(description="one line: what the fix does")
    explanation: str = Field(description="2-4 sentences: why this addresses the root cause")
    risk: Literal["low", "medium", "high"]
    rollback: str = Field(description="how to undo the change if it makes things worse")
    tests: list[str] = Field(
        default_factory=list, description="how to verify the fix after deploying, 1-3 items"
    )
    edits: list[Edit] = Field(
        min_length=1, max_length=3, description="prefer ONE small edit; at most three"
    )
