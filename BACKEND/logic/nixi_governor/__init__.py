"""nixi_governor — the governor daemon (LAW 0).

Per _NIXSTRING_BROWSER/nixi/SKILLS.md, nixi is:
  - the FIRST agent
  - a daemon process that runs always
  - maintains the connection graph between every webapp
  - reconciles tri-1 conflicts while maintaining production order
  - wuriabe (editable prompt) while running

Submodules:
  store       — SQLite persistence for webapps + graph + reconciliations + prompts
  graph       — connection graph logic (find pairs, compute weight)
  reconcile   — tri-1 conflict resolution loop
  server      — daemon + tick loop + HTTP surface
  prompt      — wuriabe prompt store
"""