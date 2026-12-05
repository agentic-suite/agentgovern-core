permit (principal, action, resource) when { context.target like "*.example;com" };
permit (principal, action, resource) when { context.target like "literal \* star;" };
permit (principal, action, resource) when { context["target"] like "a*" && [1, 2, 3].contains(context.risk) };
