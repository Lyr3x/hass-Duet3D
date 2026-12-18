"""HTTP view serving the toolpath of the current job to the card."""
from __future__ import annotations

from aiohttp import web

from homeassistant.components.http import HomeAssistantView

from .const import DOMAIN


class DuetToolpathView(HomeAssistantView):
    """GET /api/duet3d/<entry_id>/toolpath (needs a Home Assistant login)."""

    url = "/api/duet3d/{entry_id}/toolpath"
    name = "api:duet3d:toolpath"
    requires_auth = True

    async def get(self, request: web.Request, entry_id: str) -> web.Response:
        hass = request.app["hass"]
        entry_data = hass.data.get(DOMAIN, {}).get(entry_id)
        if not isinstance(entry_data, dict) or "coordinator" not in entry_data:
            return self.json_message("Unknown printer", 404)
        coordinator = entry_data["coordinator"]
        if coordinator.toolpath_status == "loading":
            return self.json({"status": "loading", "file": coordinator.toolpath_file}, 202)
        if coordinator.toolpath_status != "ready" or coordinator.toolpath_data is None:
            return self.json({"status": coordinator.toolpath_status}, 404)
        return web.Response(
            body=coordinator.toolpath_data,
            content_type="application/octet-stream",
            headers={
                "Content-Encoding": "gzip",
                "Cache-Control": "no-store",
            },
        )
