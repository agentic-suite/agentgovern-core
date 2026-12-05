// A rule per declared tool, as `policy init --from-tools` writes them (design/decide.md §14).
@id("tools.lookup") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"tool.read", resource == Agentgovern::Tool::"lookup");
