# Ocean TMS development

- Develop on topic branches based on dev. Target dev for changes and main for releases. Preserve published history.
- Read the product name from frontend/src/i18n/brand.json. Put interface text in frontend/src/i18n/ru.json and use the existing t and msg helpers. Preserve wire identifiers, storage keys, user content and historical snapshots.
- Preserve approved case versions, individual attempts, access checks and optimistic concurrency. Never record a pass for an unexecuted step.
- Use only synthetic fixtures. Keep deployment data, private hosts, credentials, settings, reports and attachments out of Git. Run python3 tools/check_repository.py against the staged files before publication.
- Follow the isolated Compose workflow in README.md. Check migration drift and run pytest, localization guards and browser tests after relevant changes. Use pytest-django and the existing Python Playwright service.
- Keep package versions and container digests pinned. Review provenance, integrity, vulnerabilities and at least 14 full days of release history before adding dependencies. Use non-root containers, keep npm lifecycle scripts disabled and use offline uv with verified wheels and hashes. Do not install project packages globally.
