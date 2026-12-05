permit (principal, action, resource) when { context.target == "a;b" };
permit (principal, action, resource) when { context.target == "quote \" and ; inside" };
permit (principal, action, resource) when { context.target == "backslash \\" && context.harness == ";" };
permit (principal, action, resource) when { context.target == "// not a comment;" };
