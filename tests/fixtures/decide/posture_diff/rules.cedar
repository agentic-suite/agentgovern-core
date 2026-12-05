// Added: a rule the preset does not have.
@id("rules.http_get_docs")
@reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"http.get", resource)
when { context.target == "docs.example.com" };
