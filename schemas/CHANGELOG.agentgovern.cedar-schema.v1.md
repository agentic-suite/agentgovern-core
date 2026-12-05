# agentgovern.cedar-schema.v1 changelog

## v1 - 0.1.0
- Initial publication: entities Agent and Tool, the Session and Context types, one action group per vocabulary domain and one action per vocabulary pair. Adding an action or an attribute stays v1; removing or retyping one needs v2.
- Declared tools: when `tools.toml` declares tools, the schema Cedar loads adds `entity DeclaredTool enum [...]` and makes `Tool` a member of it (`entity Tool in [DeclaredTool]`); every action's resource stays `[Tool]`. A call to a declared tool is its `Tool` in its `DeclaredTool`, so rules name it with `resource in Agentgovern::DeclaredTool::"<name>"` and a rule on its `Tool` keeps matching it.
