async def dry_run_plan(client, operations):
    # Not retried: a repeated propose would leave an orphan plan.
    result = await client.post("plans/", {"operations": operations})
    return {"ok": True, **result["data"]} if result["ok"] else result


async def run_plan(client, plan_id):
    # Safe to retry: execute is repeat-safe per plan_id on the server.
    result = await client.post(f"plans/{plan_id}/execute/", retry=True)
    return {"ok": True, **result["data"]} if result["ok"] else result