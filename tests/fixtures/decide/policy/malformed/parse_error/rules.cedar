// A rule with a repeated scope token.
@id("allow.reads") @reason_code("policy_match")
permit (principal, action, resource);

@id("broken") @reason_code("policy_match")
permit (principal, action, resource resource);
