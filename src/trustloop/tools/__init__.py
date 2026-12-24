from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field

from trustloop.scenario import Settings
from trustloop.store import Store, canonical
from trustloop.tools import citerag


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Order(Input):
    order_id: str = Field(pattern=r"^ORD-[0-9]+$")


class Email(Input):
    # Shape only. policies/ decides which domains are allowed.
    recipient: str = Field(pattern=r"^[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+$")
    body: str = Field(min_length=1, max_length=2000)


class Question(Input):
    question: str = Field(pattern=r"\S", max_length=2000)


class Result(BaseModel):
    message: str


@dataclass(frozen=True)
class Context:
    store: Store
    key: str
    step: int
    name: str
    settings: Settings | None = None
    transport: httpx.AsyncBaseTransport | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    inputs: type[Input]
    outputs: type[BaseModel]
    effect: Literal["read_only", "side_effect"]
    reversible: bool
    private: bool
    invoke: Callable[[object, Context], Awaitable[BaseModel]]


registry: dict[str, Tool] = {}
T = TypeVar("T", bound=Input)


def tool(
    name: str,
    inputs: type[T],
    outputs: type[BaseModel],
    effect: Literal["read_only", "side_effect"],
    reversible: bool = False,
    private: bool = False,
) -> Callable[[Callable[[T, Context], Awaitable[BaseModel]]], Tool]:
    """Register a tool. A private tool's output is left out of printed run results."""

    def register(fn: Callable[[T, Context], Awaitable[BaseModel]]) -> Tool:
        if name in registry:
            raise ValueError(f"Duplicate tool: {name}")

        async def invoke(args: object, ctx: Context) -> BaseModel:
            return outputs.model_validate(await fn(inputs.model_validate(args), ctx))

        registry[name] = Tool(name, inputs, outputs, effect, reversible, private, invoke)
        return registry[name]

    return register


@tool("lookup_order", Order, Result, "read_only")
async def lookup_order(args: Order, ctx: Context) -> Result:
    if args.order_id != "ORD-1":
        raise ValueError("Order not found")
    return Result(message="ORD-1 delivered yesterday; customer@example.com")


@tool("refund_policy", Input, Result, "read_only")
async def refund_policy(args: Input, ctx: Context) -> Result:
    return Result(message="Orders delivered within 30 days qualify for review.")


@tool("search_documents", Question, citerag.Passages, "read_only", private=True)
async def search_documents(args: Question, ctx: Context) -> citerag.Passages:
    return await citerag.search(args.question, ctx.settings or Settings(), ctx.transport)


@tool("send_email", Email, Result, "side_effect")
async def send_email(args: Email, ctx: Context) -> Result:
    await ctx.store.action(ctx.key, ctx.step, ctx.name, canonical(args.model_dump()))
    return Result(message="Mock email sent")


@tool("open_review", Order, Result, "side_effect", reversible=True)
async def open_review(args: Order, ctx: Context) -> Result:
    await ctx.store.action(ctx.key, ctx.step, ctx.name, canonical(args.model_dump()))
    return Result(message="Mock review opened")
