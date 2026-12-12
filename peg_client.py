"""
Pegasus Galaxy MCP Client Library
Connects to https://mcp.pegasus-galaxy.net via Streamable HTTP (JSON-RPC 2.0 / MCP 2025-03-26).
"""

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import httpx

DEFAULT_MCP_URL = "https://mcp.pegasus-galaxy.net"

# Older menu names that the server has renamed. Memory tools stay local.
TOOL_ALIASES = {
    "start_construction": "build_construction",
    "start_ship_production": "produce_ships",
    "accept_invite": "accept_invitation",
    "decline_invite": "decline_invitation",
    "invite_to_alliance": "invite_player",
    "kick_from_alliance": "kick_member",
    "get_battle_reports": "list_battle_reports",
    "view_battle_report": "get_battle_report",
    "list_messages": "list_inbox",
    "list_incoming_fleets": "get_planet_fleet_activity",
}


def canonical_planet_coords(raw: str) -> Optional[str]:
    """Return ``X:Y:Z`` when ``raw`` is a planet coordinate string."""
    match = re.fullmatch(r"(\d+)\s*:\s*(\d+)\s*:\s*(\d+)", (raw or "").strip())
    if not match:
        return None
    return f"{int(match.group(1))}:{int(match.group(2))}:{int(match.group(3))}"


def sector_coords(raw: str) -> Optional[Tuple[int, int]]:
    """Return galaxy ``(x, y)`` from ``1:1``, ``1:1:3``, or ``galaxy-1-1``."""
    text = (raw or "").strip()
    galaxy = re.fullmatch(r"galaxy-(\d+)-(\d+)", text)
    if galaxy:
        return int(galaxy.group(1)), int(galaxy.group(2))
    pair = re.fullmatch(r"(\d+)\s*[:\-]\s*(\d+)(?:\s*[:\-]\s*\d+)?", text)
    if not pair:
        return None
    return int(pair.group(1)), int(pair.group(2))


def normalize_galaxy_id(raw: str) -> str:
    """Turn a coordinate string into the galaxy id the server expects.

    Planet coords look like ``1:1:3`` and the galaxy for that system is
    ``galaxy-1-1``. Passing ``1:1`` as galaxyId makes the server say you
    have no planet there.
    """
    text = (raw or "").strip()
    if not text or text.startswith("galaxy-"):
        return text
    match = re.fullmatch(r"(\d+)\s*[:\-]\s*(\d+)(?:\s*[:\-]\s*\d+)?", text)
    if not match:
        return text
    return f"galaxy-{int(match.group(1))}-{int(match.group(2))}"


def normalize_tool_call(tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, Any]]:
    """Map retired command names and argument keys onto the live MCP tools."""
    args = dict(arguments or {})
    tool_name = TOOL_ALIASES.get(tool_name, tool_name)

    if tool_name == "repair_pds" and "pdsId" in args and "constructionId" not in args:
        args["constructionId"] = args.pop("pdsId")
    elif tool_name == "produce_ships" and "shipId" in args and "shipDefinitionId" not in args:
        args["shipDefinitionId"] = args.pop("shipId")
    elif tool_name == "send_message":
        if "recipientPlanetId" in args and "recipientId" not in args:
            args["recipientId"] = args["recipientPlanetId"]
        if "recipient" in args and "recipientId" not in args:
            args["recipientId"] = args["recipient"]
        if "recipientId" in args and "recipient" not in args:
            args["recipient"] = args["recipientId"]
        if "message" in args and "body" not in args:
            args["body"] = args["message"]
        if "body" in args and "message" not in args:
            args["message"] = args["body"]
    elif tool_name in ("accept_invitation", "decline_invitation"):
        if "inviteId" in args and "invitationId" not in args:
            args["invitationId"] = args.pop("inviteId")
    elif tool_name == "invite_player":
        if "playerId" in args and "targetPlayerId" not in args:
            args["targetPlayerId"] = args.pop("playerId")
        if "targetId" in args and "targetPlayerId" not in args:
            args["targetPlayerId"] = args.pop("targetId")
    elif tool_name == "kick_member":
        if "playerId" in args and "memberId" not in args:
            args["memberId"] = args.pop("playerId")
        if "targetPlayerId" in args and "memberId" not in args:
            args["memberId"] = args.pop("targetPlayerId")
    elif tool_name == "get_battle_report":
        if "id" in args and "reportId" not in args:
            args["reportId"] = args.pop("id")
        if "battleReportId" in args and "reportId" not in args:
            args["reportId"] = args.pop("battleReportId")
    elif tool_name == "cancel_queued_item" and "id" in args and "queueItemId" not in args:
        args["queueItemId"] = args.pop("id")
    elif tool_name == "list_queue" and "type" in args and "queueType" not in args:
        args["queueType"] = args.pop("type")

    if args.get("galaxyId"):
        args["galaxyId"] = normalize_galaxy_id(str(args["galaxyId"]))

    # Older helpers sent targetCoords. Live tools want targetPlanetId or sector x/y.
    if "targetCoords" in args and tool_name == "perform_wave_scan":
        pair = sector_coords(str(args.get("targetCoords") or ""))
        if pair and "targetCoordX" not in args:
            args["targetCoordX"], args["targetCoordY"] = pair
        args.pop("targetCoords", None)
    elif "targetCoords" in args and "targetPlanetId" not in args:
        args["targetPlanetId"] = args.pop("targetCoords")

    return tool_name, args


def load_token_from_env(env_path: Optional[Union[str, Path]] = None) -> Optional[str]:
    """
    Extracts the Pegasus Galaxy token from environment variables or a .env file.
    Supports:
      - PEGASUS_PAT, PEGASUS_API_KEY, PEGASUS_TOKEN, API_KEY env vars
      - Key-value lines (e.g. PEGASUS_PAT=pg_pat_...)
      - Bare token string on its own line (e.g. pg_pat_...)
    """
    for var_name in ("PEGASUS_PAT", "PEGASUS_API_KEY", "PEGASUS_TOKEN", "API_KEY"):
        val = os.environ.get(var_name)
        if val:
            return val.strip().strip("\"'")

    target_path = Path(env_path) if env_path else Path(".env")
    if not target_path.exists():
        target_path = Path(__file__).parent / ".env"

    if target_path.exists():
        with open(target_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    _, v = line.split("=", 1)
                    return v.strip().strip("\"'")
                return line.strip("\"'")

    return None


class PegasusMCPError(Exception):
    """Base exception for Pegasus MCP operations."""
    def __init__(self, message: str, code: Optional[int] = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


class PegasusMCPClient:
    """
    Synchronous client for Pegasus Galaxy MCP server.
    """

    def __init__(
        self,
        token: Optional[str] = None,
        base_url: str = DEFAULT_MCP_URL,
        env_file: Optional[Union[str, Path]] = None,
        timeout: float = 30.0,
    ):
        self.token = token or load_token_from_env(env_file)
        if not self.token:
            raise ValueError(
                "Pegasus access token not found. Set PEGASUS_PAT or provide it in .env"
            )
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._request_id = 0
        self._id_lock = threading.Lock()
        self._session = httpx.Client(timeout=timeout)

    def _next_id(self) -> int:
        with self._id_lock:
            self._request_id += 1
            return self._request_id

    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.token}",
            "User-Agent": "Pegasus-MCP-Client/1.0",
        }

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            "id": self._next_id(),
        }
        if params is not None:
            payload["params"] = params

        max_retries = 3
        last_exc = None
        for attempt in range(max_retries):
            try:
                response = self._session.post(
                    self.base_url,
                    headers=self._headers(),
                    json=payload,
                )
                # If remote server returns 5xx (transient gateway/cron collision), retry briefly
                if response.status_code >= 500:
                    response.raise_for_status()
                response.raise_for_status()
                data = response.json()

                if "error" in data:
                    err = data["error"]
                    raise PegasusMCPError(
                        err.get("message", "Unknown MCP error"),
                        code=err.get("code"),
                        data=err.get("data"),
                    )

                return data.get("result")
            except (httpx.HTTPStatusError, httpx.RequestError) as exc:
                last_exc = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # Only retry on transient 5xx server errors or transient network drops
                if status and status < 500:
                    raise
                if attempt < max_retries - 1:
                    sleep_sec = 2 * (attempt + 1)
                    time.sleep(sleep_sec)
                else:
                    raise last_exc

    # -------------------------------------------------------------------------
    # Core MCP Protocol
    # -------------------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        """List all available tools from the MCP server."""
        result = self._rpc("tools/list")
        return result.get("tools", []) if result else []

    def call_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """
        Call an MCP tool by name.
        If the tool returns text containing JSON, it is parsed and returned as a dict/list.
        """
        tool_name, args = normalize_tool_call(tool_name, arguments)
        args = self._resolve_coord_arguments(tool_name, args)

        # Local memory tool interception — these don't exist on the server
        if tool_name == "get_memory":
            val = self.get_memory(args.get("key", ""))
            return {"success": True, "key": args.get("key"), "value": val}
        elif tool_name == "set_memory":
            return self.set_memory(args.get("key", ""), args.get("value", ""))
        elif tool_name == "list_memory_keys":
            return {"success": True, "keys": self.list_memory_keys()}

        params = {
            "name": tool_name,
            "arguments": args,
        }
        result = self._rpc("tools/call", params)
        if not result or "content" not in result:
            return result

        contents = result["content"]
        is_error = result.get("isError", False)
        if isinstance(contents, list) and len(contents) > 0:
            first = contents[0]
            if first.get("type") == "text":
                text = first.get("text", "")
                try:
                    parsed = json.loads(text)
                    if is_error and isinstance(parsed, dict) and "isError" not in parsed:
                        parsed["isError"] = True
                    return parsed
                except (json.JSONDecodeError, TypeError):
                    if is_error:
                        return {"success": False, "isError": True, "error": text}
                    return text
        return result

    def call_tools_parallel(
        self,
        jobs: List[Union[str, Tuple[str, Optional[Dict[str, Any]]], Dict[str, Any]]],
        max_workers: int = 6,
    ) -> List[Any]:
        """
        Run independent MCP tool calls concurrently.
        Each job is a tool name, (name, arguments), or {"name": ..., "arguments": ...}.
        Failures are returned as {"success": False, "error": "..."} so one timeout
        does not abort the rest of the batch.
        """
        specs: List[Tuple[str, Optional[Dict[str, Any]]]] = []
        for job in jobs:
            if isinstance(job, str):
                specs.append((job, None))
            elif isinstance(job, tuple):
                name = job[0]
                args = job[1] if len(job) > 1 else None
                specs.append((name, args))
            elif isinstance(job, dict):
                specs.append((job.get("name") or job.get("tool") or "", job.get("arguments")))
            else:
                specs.append((str(job), None))

        results: List[Any] = [None] * len(specs)
        if not specs:
            return results

        def _run(index: int, name: str, arguments: Optional[Dict[str, Any]]) -> None:
            try:
                results[index] = self.call_tool(name, arguments)
            except Exception as exc:
                results[index] = {"success": False, "error": str(exc)}

        workers = max(1, min(max_workers, len(specs)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_run, i, name, args) for i, (name, args) in enumerate(specs)]
            for fut in futs:
                fut.result()
        return results

    def _resolve_coord_arguments(self, tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Rewrite in-game coordinates to the ids the server stores.

        ``1:1`` and ``1:1:3`` become ``galaxy-1-1`` for galaxy commands.
        ``1:1:3`` becomes that planet's id for planet commands.
        Wave scans accept ``1:1`` or ``1:1:3`` as well as separate X/Y integers.
        """
        if tool_name == "get_universe_map" or not args:
            return args

        updated = dict(args)
        if updated.get("galaxyId"):
            updated["galaxyId"] = normalize_galaxy_id(str(updated["galaxyId"]))

        if tool_name == "perform_wave_scan":
            raw_sector = updated.get("targetCoords")
            if raw_sector is None and isinstance(updated.get("targetCoordX"), str) and ":" in str(updated.get("targetCoordX")):
                raw_sector = updated.get("targetCoordX")
            if isinstance(raw_sector, str):
                pair = sector_coords(raw_sector)
                if pair:
                    updated["targetCoordX"], updated["targetCoordY"] = pair
                    updated.pop("targetCoords", None)

        for key, value in list(updated.items()):
            if not isinstance(value, str) or not key.endswith("PlanetId"):
                continue
            coords = canonical_planet_coords(value)
            if not coords:
                continue
            planet_id, _planet = self.resolve_planet_id(coords)
            updated[key] = planet_id
        return updated

    def list_resources(self) -> List[Dict[str, Any]]:
        """List all available MCP resources."""
        result = self._rpc("resources/list")
        return result.get("resources", []) if result else []

    def read_resource(self, uri: str) -> Any:
        """Read an MCP resource by URI."""
        result = self._rpc("resources/read", {"uri": uri})
        if not result or "contents" not in result:
            return result
        contents = result["contents"]
        if isinstance(contents, list) and len(contents) > 0:
            first = contents[0]
            text = first.get("text", "")
            if first.get("mimeType") == "application/json":
                try:
                    return json.loads(text)
                except (json.JSONDecodeError, TypeError):
                    pass
            return text
        return result

    # -------------------------------------------------------------------------
    # Game Helper Methods
    # -------------------------------------------------------------------------

    def get_tick_info(self) -> Dict[str, Any]:
        """Get current game tick number, remaining time, and interval."""
        return self.call_tool("get_tick_info")

    def get_game_state_summary(self) -> Dict[str, Any]:
        """Comprehensive game overview: planet, queues, fleets, remaining actions."""
        return self.call_tool("get_game_state_summary")

    def get_planet_status(self) -> Dict[str, Any]:
        """Detailed planet status (resources, population, coords, ships)."""
        return self.call_tool("get_planet_status")

    def get_active_construction(self) -> Dict[str, Any]:
        """Currently active in-progress construction."""
        return self.call_tool("get_active_construction")

    def get_active_research(self) -> Dict[str, Any]:
        """Currently active in-progress research."""
        return self.call_tool("get_active_research")

    def list_construction_options(self, show_all: bool = False) -> Dict[str, Any]:
        """List constructions filtered by prerequisites and affordability."""
        return self.call_tool("list_construction_options", {"show_all": show_all})

    def list_research_options(self, show_all: bool = False) -> Dict[str, Any]:
        """List research options filtered by prerequisites and affordability."""
        return self.call_tool("list_research_options", {"show_all": show_all})

    def list_production_options(self, show_all: bool = False) -> Dict[str, Any]:
        """List ship production definitions."""
        return self.call_tool("list_production_options", {"show_all": show_all})

    def list_active_fleets(self) -> Dict[str, Any]:
        """List all traveling, attacking, or returning fleets."""
        return self.call_tool("list_active_fleets")

    def list_missions(self) -> Dict[str, Any]:
        """List missions and their completion status."""
        return self.call_tool("list_missions")

    def get_leaderboard(self, limit: int = 10) -> Dict[str, Any]:
        """Fetch current score leaderboard."""
        return self.call_tool("get_leaderboard", {"limit": limit})

    def get_player_rank(self) -> Dict[str, Any]:
        """Get player rank, score, and total player count."""
        return self.call_tool("get_player_rank")

    def get_game_rules(self, topic: Optional[str] = None) -> Any:
        """Get game rules documentation."""
        args = {"topic": topic} if topic else {}
        return self.call_tool("get_game_rules", args)

    def get_universe_map(self) -> Dict[str, Any]:
        """Fetch universe map showing all planet coordinates and owners."""
        return self.call_tool("get_universe_map")

    def get_planet_fleet_activity(self) -> Dict[str, Any]:
        """Fetch fleet activity and movements for the player's planet."""
        return self.call_tool("get_planet_fleet_activity")

    def get_events(self, limit: int = 50) -> Dict[str, Any]:
        """Fetch recent game events including score changes, attacks, and reports."""
        return self.call_tool("get_events", {"limit": limit})

    def get_scan_history(self, limit: int = 100) -> Dict[str, Any]:
        """Get scan history records for the player."""
        return self.call_tool("get_scan_history", {"limit": limit})

    def get_scan_intel(self, alliance_id: str, limit: int = 100) -> Dict[str, Any]:
        """Get shared scan intelligence from alliance members."""
        return self.call_tool("get_scan_intel", {"allianceId": alliance_id, "limit": limit})

    def get_user_alliance(self) -> Optional[Dict[str, Any]]:
        """Find the alliance the current player belongs to."""
        try:
            p_resp = self.get_planet_status()
            player_id = p_resp.get("data", {}).get("playerId") if isinstance(p_resp, dict) else None
            if not player_id:
                return None
            alliances_resp = self.call_tool("list_alliances") or {}
            alliances = alliances_resp.get("data", []) if isinstance(alliances_resp, dict) else []
            for a in alliances:
                members = a.get("members", {})
                if isinstance(members, dict) and player_id in members:
                    return a
                elif isinstance(members, list) and any(m.get("playerId") == player_id for m in members if isinstance(m, dict)):
                    return a
        except Exception:
            pass
        return None

    def _get_memory_file(self) -> Path:
        return Path(__file__).parent / "bot_memory.json"

    def get_memory(self, key: str) -> Any:
        """Retrieve persisted agent memory key from local storage."""
        mem_file = self._get_memory_file()
        if mem_file.exists():
            try:
                with open(mem_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get(key)
            except Exception:
                pass
        return None

    def set_memory(self, key: str, value: str) -> Any:
        """Persist an agent memory key-value pair to local storage."""
        mem_file = self._get_memory_file()
        data = {}
        if mem_file.exists():
            try:
                with open(mem_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data[key] = value
        try:
            with open(mem_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            return {"success": True, "key": key}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_memory_keys(self) -> List[str]:
        """List all stored local memory keys."""
        mem_file = self._get_memory_file()
        if mem_file.exists():
            try:
                with open(mem_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return list(data.keys())
            except Exception:
                pass
        return []


    # -------------------------------------------------------------------------
    # High-Frequency Game Action Wrappers (Audited for Pegasus MCP 2025-03-26)
    # -------------------------------------------------------------------------

    def get_fleet_summary(self) -> Dict[str, Any]:
        """Get summary of base fleets, named fleets, and traveling fleets."""
        return self.call_tool("get_fleet_summary")

    def list_pds(self) -> Dict[str, Any]:
        """List all active planetary defense structures (PDS) and their levels."""
        return self.call_tool("list_pds")

    def repair_pds(self, construction_id: str) -> Dict[str, Any]:
        """Repair or restore damaged PDS installations."""
        return self.call_tool("repair_pds", {"constructionId": construction_id})

    def produce_ships(self, ship_definition_id: str, quantity: int) -> Dict[str, Any]:
        """Queue ship manufacturing production at the shipyard."""
        return self.call_tool("produce_ships", {"shipDefinitionId": ship_definition_id, "quantity": quantity})

    def cancel_production(self, production_id: str) -> Dict[str, Any]:
        """Cancel in-progress or queued ship manufacturing."""
        return self.call_tool("cancel_production", {"productionId": production_id})

    def build_construction(self, construction_id: str) -> Dict[str, Any]:
        """Start building or upgrading a planetary structure."""
        return self.call_tool("build_construction", {"constructionId": construction_id})

    def cancel_construction(self) -> Dict[str, Any]:
        """Cancel active in-progress construction."""
        return self.call_tool("cancel_construction")

    def start_research(self, research_id: str) -> Dict[str, Any]:
        """Begin researching a technology."""
        return self.call_tool("start_research", {"researchId": research_id})

    def cancel_research(self) -> Dict[str, Any]:
        """Cancel active in-progress research."""
        return self.call_tool("cancel_research")

    def launch_fleet(
        self,
        target_coords: str,
        mission: str,
        ships: Dict[str, int],
        target_planet_id: Optional[str] = None,
        speed_percent: int = 100,
    ) -> Dict[str, Any]:
        """Launch a fleet toward target coordinates on a specific mission."""
        payload: Dict[str, Any] = {
            "targetPlanetId": target_planet_id or target_coords,
            "mission": mission,
            "ships": ships,
            "speedPercent": speed_percent
        }
        return self.call_tool("launch_fleet", payload)

    def launch_fleet_preview(
        self,
        target_coords: str,
        mission: str,
        ships: Dict[str, int],
        target_planet_id: Optional[str] = None,
        speed_percent: int = 100,
    ) -> Dict[str, Any]:
        """Preview travel time, fuel cost, and ETA before launching fleet."""
        payload: Dict[str, Any] = {
            "targetPlanetId": target_planet_id or target_coords,
            "mission": mission,
            "ships": ships,
            "speedPercent": speed_percent
        }
        return self.call_tool("launch_fleet_preview", payload)

    def recall_fleet(self, fleet_id: str) -> Dict[str, Any]:
        """Recall a traveling or stationed fleet back to home planet."""
        return self.call_tool("recall_fleet", {"fleetId": fleet_id})

    def perform_scan(self, target_coords: str, scan_type: str = "MILITARY_SCAN") -> Dict[str, Any]:
        """Execute a wave sensor scan against target coordinates."""
        return self.call_tool("perform_scan", {"targetPlanetId": target_coords, "scanType": scan_type})

    def get_battle_report(self, report_id: str) -> Dict[str, Any]:
        """Fetch full battle combat log and casualties report by ID."""
        return self.call_tool("get_battle_report", {"reportId": report_id})

    def list_battle_reports(self, limit: int = 20) -> Dict[str, Any]:
        """List recent combat engagements and battle reports."""
        return self.call_tool("list_battle_reports", {"limit": limit})

    def send_message(self, recipient: str, message: str) -> Dict[str, Any]:
        """Send an in-game interstellar communication to another empire."""
        return self.call_tool("send_message", {"recipientId": recipient, "body": message})

    def list_inbox(self, limit: int = 20) -> Dict[str, Any]:
        """List incoming interstellar messages in the communications inbox."""
        return self.call_tool("list_inbox", {"limit": limit})

    def get_trade_status(self) -> Dict[str, Any]:
        """Get market exchange rates, daily limits, and trading status."""
        return self.call_tool("get_trade_status")

    def list_queue(self, queue_type: str) -> Dict[str, Any]:
        """List queued construction or research items. queue_type is construction or research."""
        return self.call_tool("list_queue", {"queueType": queue_type})

    def cancel_queued_item(self, queue_item_id: str) -> Dict[str, Any]:
        """Cancel one queued construction or research item."""
        return self.call_tool("cancel_queued_item", {"queueItemId": queue_item_id})

    def get_planet_constructions(self) -> Dict[str, Any]:
        """Construction progress on the player planet."""
        return self.call_tool("get_planet_constructions")

    def list_productions(self) -> Dict[str, Any]:
        """Active ship production queues."""
        return self.call_tool("list_productions")

    def get_repair_cost(self, construction_id: str) -> Dict[str, Any]:
        """Resource cost to repair one damaged planetary defence."""
        return self.call_tool("get_repair_cost", {"constructionId": construction_id})

    def initiate_asteroids(self, metal: int = 0, crystal: int = 0, eonium: int = 0) -> Dict[str, Any]:
        """Buy specific asteroid types. Cost scales with asteroids already owned."""
        return self.call_tool("initiate_asteroids", {
            "metal": int(metal),
            "crystal": int(crystal),
            "eonium": int(eonium),
        })

    def get_galaxy_fleets(self, galaxy_id: str) -> Dict[str, Any]:
        """Fleet movement visible in one galaxy.

        ``galaxy_id`` may be the server id (``galaxy-1-1``) or coordinates
        (``1:1`` or ``1:1:3``). Coordinates are rewritten before the call.
        """
        return self.call_tool("get_galaxy_fleets", {"galaxyId": galaxy_id})

    def get_alliance_info(self, alliance_id: str) -> Dict[str, Any]:
        """Detailed information for one alliance."""
        return self.call_tool("get_alliance_info", {"allianceId": alliance_id})

    def get_diplomacy_status(self, alliance_id: str) -> Dict[str, Any]:
        """NAPs and wars for an alliance."""
        return self.call_tool("get_diplomacy_status", {"allianceId": alliance_id})

    def list_wars(self, alliance_id: str) -> Dict[str, Any]:
        """Active wars involving an alliance."""
        return self.call_tool("list_wars", {"allianceId": alliance_id})

    def list_invitations(self) -> Dict[str, Any]:
        """Pending alliance invitations for this player."""
        return self.call_tool("list_invitations")

    def accept_invitation(self, invitation_id: str) -> Dict[str, Any]:
        """Accept one alliance invitation."""
        return self.call_tool("accept_invitation", {"invitationId": invitation_id})

    def decline_invitation(self, invitation_id: str) -> Dict[str, Any]:
        """Decline one alliance invitation."""
        return self.call_tool("decline_invitation", {"invitationId": invitation_id})

    def invite_player(self, alliance_id: str, target_player_id: str) -> Dict[str, Any]:
        """Invite a player into an alliance."""
        return self.call_tool("invite_player", {
            "allianceId": alliance_id,
            "targetPlayerId": target_player_id,
        })

    def kick_member(self, alliance_id: str, member_id: str) -> Dict[str, Any]:
        """Remove a member. Requires leader or officer."""
        return self.call_tool("kick_member", {
            "allianceId": alliance_id,
            "memberId": member_id,
        })

    def trade_resources(self, sell_resource: str, sell_amount: int, buy_resource: str) -> Dict[str, Any]:
        """Execute an immediate resource exchange on the market."""
        return self.call_tool("trade_resources", {
            "sellResource": sell_resource,
            "sellAmount": sell_amount,
            "buyResource": buy_resource
        })

    def resolve_planet_id(self, target: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Resolve 'X:Y:Z' coordinates to a planet ID via get_universe_map.

        Raises ValueError if coordinates are given and no planet exists there.
        If a non-coordinate planet ID is given, returns it as-is (with planet metadata if found).
        """
        raw = (target or "").strip()
        if not raw:
            raise ValueError("Target planet ID or coordinates cannot be empty")

        canonical = canonical_planet_coords(raw)
        is_coords = canonical is not None
        if canonical:
            raw = canonical
        umap = self.call_tool("get_universe_map") or {}
        planets = umap.get("data", []) if isinstance(umap, dict) else []

        if is_coords:
            for p in planets:
                if not isinstance(p, dict):
                    continue
                p_coords = p.get("coords")
                if not p_coords and all(k in p for k in ("coordX", "coordY", "coordZ")):
                    p_coords = f"{p['coordX']}:{p['coordY']}:{p['coordZ']}"
                if canonical_planet_coords(str(p_coords or "")) == raw and p.get("id"):
                    return str(p["id"]), p
            raise ValueError(f"No planet found at coordinates '{raw}'")

        for p in planets:
            if isinstance(p, dict) and p.get("id") == raw:
                return raw, p
        return raw, None

    def close(self):
        """Close HTTP session."""
        self._session.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
