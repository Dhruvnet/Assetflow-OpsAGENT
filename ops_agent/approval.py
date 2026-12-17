async def approve(client, plan_id, by):
    # Safe to retry: approve is idempotent per plan on the server.
    return await client.post(f"plans/{plan_id}/approve/", {"approval_ref": by}, retry=True)