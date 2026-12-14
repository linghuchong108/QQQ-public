# Security Policy

## Scope

QQQ may interact with market-data services, brokerage APIs, local configuration, and automated trading workflows. Security issues may therefore affect credentials, account information, data integrity, order execution, or system availability.

## Reporting a vulnerability

Please do not disclose exploitable vulnerabilities in public issues or pull requests.

If GitHub private vulnerability reporting is enabled for this repository, use the repository's **Security** tab to submit a private report. If it is not enabled, contact the maintainer through the contact information available on the maintainer's GitHub profile.

When reporting, include:

- A concise description of the issue and its potential impact.
- Affected files, versions, or configurations, if known.
- Reproduction steps or a proof of concept that does not expose real credentials or private data.
- Any suggested mitigation.

Please allow the maintainer reasonable time to investigate before making details public. This project does not currently promise a fixed response time, service-level agreement, or bug bounty.

## If a secret is exposed

If an API key, brokerage credential, token, password, or other secret may have been exposed:

1. Revoke or rotate the affected credential immediately with the issuing provider.
2. Review account activity and access logs for unauthorized use.
3. Remove the secret from the working tree and prevent it from being committed again.
4. Review repository history, branches, releases, logs, and artifacts for additional exposure.
5. Remember that rewriting Git history does not invalidate a leaked credential. Rotation is essential.

Do not paste live secrets into public reports or send them in plain text.

## Secure development guidance

- Store credentials outside source control, preferably in environment variables or a suitable secrets manager.
- Do not use real account identifiers or credentials in tests, examples, screenshots, or logs.
- Use least-privilege API permissions and separate paper-trading credentials from live-trading credentials.
- Review authentication, authorization, network exposure, order submission, and risk-control changes carefully.
- Validate external data and handle provider failures safely.
- Do not assume that a successful backtest demonstrates operational or security safety.

## Supported versions

This project is actively evolving and does not currently publish a formal list of supported security-maintenance versions. Please include the repository commit or version you are using when reporting an issue.
