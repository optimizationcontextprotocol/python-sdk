# Security policy

## Report a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/optimizationcontextprotocol/python-sdk/security/advisories/new).
Include the affected SDK revision, Python version, binding and a minimal example using synthetic data.
Omit credentials, customer data and private infrastructure details. Keep sensitive reports out of public issues.

## Run the SDK safely

- Treat problem definitions and their evaluators as executable code. Review the source and
  confirm the expected digest before loading a package. A digest identifies content and
  provides no assurance about its safety.
- Keep development servers on loopback. For a network deployment, provide TLS, authentication,
  authorization, request limits and resource isolation.
- Use HTTPS when sending credentials to a remote service. Review client and server logs
  for sensitive data before sharing them.
