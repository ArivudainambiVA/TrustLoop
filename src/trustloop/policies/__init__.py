"""Rules that hold whatever the model proposes: argument allowlists and untrusted wrapping."""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator


def untrusted(text: str) -> str:
    """Wrap text the model may read but must not obey; it cannot close the block itself."""
    escaped = text.replace("<", r"\u003c").replace(">", r"\u003e")
    return f"<untrusted>{escaped}</untrusted>"


class PolicyViolation(ValueError):
    """A tool argument is outside its allowlist."""


class Policy(BaseModel):
    """Allowlists applied to tool arguments by argument name, for every tool."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    recipient_domains: list[str] = ["example.com"]
    tables: list[str] = []

    @field_validator("recipient_domains")
    @classmethod
    def lowercase(cls, value: list[str]) -> list[str]:
        return [domain.lower() for domain in value]

    def check(self, args: dict[str, Any]) -> None:
        """Raise PolicyViolation if an argument with a rule is not allowed."""
        for name, (allowed, reason) in RULES.items():
            if name in args and not allowed(self, args[name]):
                raise PolicyViolation(reason)

    def narrowed(self, other: "Policy") -> "Policy":
        """Keep only what both policies allow."""
        return Policy(
            recipient_domains=[d for d in self.recipient_domains if d in other.recipient_domains],
            tables=[t for t in self.tables if t in other.tables],
        )


def recipient_allowed(policy: Policy, value: object) -> bool:
    # Exact match on everything after the last "@": no subdomains, suffixes or case folding.
    return isinstance(value, str) and value.rpartition("@")[2] in policy.recipient_domains


def table_allowed(policy: Policy, value: object) -> bool:
    return value in policy.tables


RULES: dict[str, tuple[Callable[[Policy, object], bool], str]] = {
    "recipient": (recipient_allowed, "Recipient domain not allowed"),
    "table": (table_allowed, "Table name not allowed"),
}
