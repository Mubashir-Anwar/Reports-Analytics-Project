# Security

## Reporting a problem

Please do **not** open a public issue for a security problem. Use **Security → Report a vulnerability** on this
repository's GitHub page, which reaches the maintainers privately. Include what you found, how to repeat it, and
what an attacker could do with it.

You will get an answer within a week. Please give us time to fix it before you talk about it in public.

## What is in scope

- The service in `backend/`, the pages in `frontend/` and `ui/`, and the Docker files in `deploy/`.
- Sign-in, rights, API keys, data-source passwords, Ask AI and MCP, embedding and the public API.

Test only on your own installation with made-up data. Never test against a server you do not run yourself.

## How the service is kept safe

The checks that run on every change, and how to run the security tests yourself, are in
[docs/SECURITY_TESTING.md](docs/SECURITY_TESTING.md). Hardening a server: [DEPLOYMENT.md](DEPLOYMENT.md).
