#!/usr/bin/env python3
"""
Remove pets from every asset tagged "remove_pet_tag" in Immich:
1. Find all assets with the tag
2. Delete each face assigned to a pet, i.e. a person named "pet: ..." or
   "pet : ..." (soft delete, so face recognition does not bring it back).
   Other people, the pet entry itself and the photo are kept
3. Remove the tag from assets that were fully processed

Usage:
    python3 user_scripts/remove_tagged_pet.py [--dry-run]
"""

import asyncio
import os
import re
import sys
import httpx

BASE_URL = os.environ.get("IMMICH_BASE_URL", "http://localhost:2283").rstrip("/")
API_KEY = os.environ.get("IMMICH_API_KEY", "")

if not API_KEY:
    print("Error: IMMICH_API_KEY environment variable required")
    sys.exit(1)

HEADERS = {
    "x-api-key": API_KEY,
    "Accept": "application/json",
    "Content-Type": "application/json",
}

TAG_NAME = "remove_pet_tag"
PET_NAME = re.compile(r"\s*pet\s*:", re.IGNORECASE)


async def get_tag_id(client: httpx.AsyncClient) -> str | None:
    resp = await client.get(f"{BASE_URL}/api/tags")
    resp.raise_for_status()
    return next((t["id"] for t in resp.json() if t["value"] == TAG_NAME), None)


async def get_tagged_assets(client: httpx.AsyncClient, tag_id: str) -> list[dict]:
    assets: list[dict] = []
    page = 1
    while page:
        resp = await client.post(
            f"{BASE_URL}/api/search/metadata",
            json={"tagIds": [tag_id], "page": int(page), "size": 200},
        )
        resp.raise_for_status()
        data = resp.json()["assets"]
        assets.extend(data["items"])
        page = data.get("nextPage")
    return assets


async def process_asset(client: httpx.AsyncClient, asset: dict, dry_run: bool) -> int:
    resp = await client.get(f"{BASE_URL}/api/faces", params={"id": asset["id"]})
    resp.raise_for_status()
    faces = [
        f for f in resp.json()
        if f.get("person") and PET_NAME.match(f["person"].get("name") or "")
    ]
    names = [f["person"]["name"] for f in faces]
    print(f"  {asset['originalFileName']}: {', '.join(names) or 'no pets'}")

    if not dry_run:
        for face in faces:
            r = await client.request(
                "DELETE", f"{BASE_URL}/api/faces/{face['id']}", json={"force": False}
            )
            r.raise_for_status()
    return len(faces)


async def untag(client: httpx.AsyncClient, tag_id: str, asset_ids: list[str]) -> int:
    removed = 0
    for i in range(0, len(asset_ids), 100):
        resp = await client.request(
            "DELETE",
            f"{BASE_URL}/api/tags/{tag_id}/assets",
            json={"ids": asset_ids[i : i + 100]},
        )
        resp.raise_for_status()
        removed += sum(1 for r in resp.json() if r.get("success"))
    return removed


async def main() -> None:
    dry_run = "--dry-run" in sys.argv[1:]
    unknown = [a for a in sys.argv[1:] if a != "--dry-run"]
    if unknown:
        print(f"Error: unknown argument(s): {' '.join(unknown)}")
        sys.exit(1)

    async with httpx.AsyncClient(timeout=60.0, headers=HEADERS) as client:
        tag_id = await get_tag_id(client)
        if not tag_id:
            print(f"Tag '{TAG_NAME}' not found, nothing to do.")
            return

        assets = await get_tagged_assets(client, tag_id)
        print(f"{len(assets)} assets tagged '{TAG_NAME}'")

        done: list[str] = []
        faces = failed = 0
        for asset in assets:
            try:
                faces += await process_asset(client, asset, dry_run)
                done.append(asset["id"])
            except httpx.HTTPError as e:
                print(f"    WARN: {asset['id']}: {e}")
                failed += 1

        if dry_run:
            print(f"\nDry run: would remove {faces} faces and untag {len(done)} assets.")
            return

        untagged = await untag(client, tag_id, done) if done else 0
        print(f"\nRemoved {faces} faces, untagged {untagged} assets, failed {failed}.")


if __name__ == "__main__":
    asyncio.run(main())
