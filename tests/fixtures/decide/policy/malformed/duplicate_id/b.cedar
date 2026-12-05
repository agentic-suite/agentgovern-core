// The same id again, in another file.
@id("allow.reads") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"fs.list", resource);
