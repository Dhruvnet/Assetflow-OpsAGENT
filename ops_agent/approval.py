async def approve(client, plan_id, by, requested_by=""):
    # Safe to retry: approve is idempotent per plan on the server.
    body = {"approval_ref": by}
    if requested_by:
        body["requested_by_ref"] = requested_by
    return await client.post(f"plans/{plan_id}/approve/", body, retry=True)