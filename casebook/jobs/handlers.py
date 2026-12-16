"""Job handlers. Each one is registered with @handler("kind")."""

import asyncio

from casebook.jobs.worker import JobContext, handler


@handler("noop")
async def noop(ctx: JobContext) -> dict:
    """Test job: counts to `n` slowly. Useful to check the progress UI."""
    total = int(ctx.payload.get("n", 5))
    ctx.update(total=total, message="Counting")
    for _ in range(total):
        await asyncio.sleep(0.5)
        ctx.advance()
    return {"message": "Done counting"}
