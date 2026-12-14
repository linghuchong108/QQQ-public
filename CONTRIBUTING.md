# Contributing to QQQ

Thank you for your interest in contributing to QQQ. Contributions may include bug fixes, tests, documentation, integrations, and improvements to research or operational tooling.

## Before you start

- For substantial changes, open an issue first to discuss the problem and proposed approach.
- Keep pull requests focused. Separate unrelated changes into separate pull requests.
- Do not include brokerage credentials, API tokens, account identifiers, private customer data, personal information, or proprietary data in issues, commits, tests, logs, or pull requests.
- Do not commit `.env` files or real secrets. Use environment variables and provide sanitized examples such as `.env.example` where appropriate.
- Confirm that you have the right to contribute the code and any third-party material you submit.

## Development workflow

1. Fork the repository.
2. Create a descriptive branch for your change.
3. Make the smallest coherent change that addresses the issue.
4. Add or update tests and documentation where applicable.
5. Run the relevant checks locally and report the exact commands and results in your pull request.
6. Open a pull request describing the motivation, implementation, testing, compatibility impact, and any operational or trading risks.

## Code and documentation expectations

- Prefer clear, maintainable Python and consistent naming.
- Handle external API failures, missing data, invalid inputs, and network errors explicitly.
- Avoid logging secrets, account identifiers, or sensitive request and response payloads.
- Keep configuration separate from source code. Never add live credentials or personal machine-specific paths.
- Preserve safe defaults. Changes affecting order submission, position sizing, execution, or risk controls require particular care.
- Document assumptions, data sources, limitations, and any behavior that could affect trading decisions.
- Do not present backtest results as a guarantee of future performance.

## Pull request checklist

- [ ] The purpose and scope of the change are clearly described.
- [ ] Relevant tests were added or updated.
- [ ] Tests and checks were run; their commands and results are included.
- [ ] Documentation and examples were updated where needed.
- [ ] No credentials, personal data, private account information, or proprietary data are included.
- [ ] Trading, execution, and risk-control implications are disclosed.
- [ ] The contribution contains only material you are authorized to submit.

## Licensing

By submitting a contribution, you agree that it may be distributed under the repository's MIT License. You retain ownership of your contribution; you grant the project and its users the rights provided by that license.
