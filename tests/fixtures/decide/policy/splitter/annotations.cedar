@id("a.one")
@reason_code("policy_match")
@note("a;b // c")
@flag
permit (
  principal,
  action == Agentgovern::Action::"fs.read",
  resource
);

@id("a.two") @reason_code("policy_match") forbid (principal, action, resource) when {
  context.path_scope == "store"
};
