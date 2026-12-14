
## Shared Graphify context
Use the graphify MCP configured for this user to query both projects: its default graph (`/home/elsbl/.graphify/workspace/graphify-out/graph.json`) is built from the DEPLOYED BL-DCMS + Operations Dashboard source; tooling in `/home/elsbl/.local/share/graphify-workspaces/bldcms-production/`. Local CLI: `/home/elsbl/.local/bin/graphify`. Read `/home/elsbl/Checksheet/GRAPHIFY-HANDOFF.md` for recent deployments and workflow decisions.
- Before exploring code, run `/home/elsbl/.local/share/graphify-workspaces/bldcms-production/freshness.sh` (FRESH/STALE).
- Query the graph (MCP `get_node` / `get_neighbors` / `shortest_path`) before broad source searches; verify important results against the actual source.
- Refresh only after tested source changes are deployed: `/home/elsbl/.local/share/graphify-workspaces/bldcms-production/refresh.sh`.
- Never index credentials or production data (allow-list: `sources.py` there), and never write Graphify output into live app folders. Do not use `graphify-rebuild-merged`; the repo-local `graphify-out/` is stale.
