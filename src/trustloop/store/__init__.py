import json
from typing import Any

import aiosqlite


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class Store:
    def __init__(self, db: aiosqlite.Connection, run_id: str):
        self.db = db
        self.run_id = run_id

    async def setup(self) -> None:
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS events (
                run_id TEXT NOT NULL, seq INTEGER NOT NULL, type TEXT NOT NULL,
                payload_json TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(run_id, seq)
            );
            CREATE TABLE IF NOT EXISTS actions (
                key TEXT PRIMARY KEY, run_id TEXT NOT NULL, step INTEGER NOT NULL,
                tool TEXT NOT NULL, args TEXT NOT NULL, undone INTEGER DEFAULT 0,
                UNIQUE(run_id, step)
            );
        """)

    async def read(self, seq: int) -> dict[str, Any] | None:
        rows = await self.db.execute_fetchall(
            "SELECT payload_json FROM events WHERE run_id=? AND seq=?", (self.run_id, seq)
        )
        row = next(iter(rows), None)
        return dict(json.loads(row[0])) if row else None

    async def event(self, seq: int, kind: str, payload: dict[str, Any]) -> None:
        values = (self.run_id, seq, kind, canonical(payload))
        await self.db.execute(
            "INSERT INTO events(run_id,seq,type,payload_json) VALUES(?,?,?,?) "
            "ON CONFLICT(run_id,seq) DO NOTHING",
            values,
        )
        await self.db.commit()
        rows = await self.db.execute_fetchall(
            "SELECT type,payload_json FROM events WHERE run_id=? AND seq=?", values[:2]
        )
        if tuple(next(iter(rows))) != values[2:]:
            raise ValueError("Conflicting event for this run and sequence")

    async def action(self, key: str, step: int, tool: str, args: str) -> None:
        values = (key, self.run_id, step, tool, args)
        await self.db.execute(
            "INSERT INTO actions(key,run_id,step,tool,args) VALUES(?,?,?,?,?) "
            "ON CONFLICT DO NOTHING",
            values,
        )
        await self.db.commit()
        rows = await self.db.execute_fetchall(
            "SELECT key,run_id,step,tool,args FROM actions WHERE key=?", (key,)
        )
        if next(iter(rows), None) != values:
            raise ValueError("Conflicting action for this key or run step")

    async def undo(self, key: str) -> None:
        await self.db.execute(
            "UPDATE actions SET undone=1 WHERE run_id=? AND key=?", (self.run_id, key)
        )
        await self.db.commit()
