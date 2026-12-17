# Contributing

Thanks for helping! Bug reports, printer dumps and pull requests are all welcome.

## Reporting a bug

Open an [issue](https://github.com/pomeroyfamily/pf-printfloor/issues/new/choose). Include the printer model and
firmware, the PrintFloor version (Settings → About), and what the card showed. The read-only scripts in
[`tools/`](tools) can dump what a printer reports; see "Diagnostic tools" in the README.

**Never post access codes, tokens, API keys, serial numbers, IP addresses or camera URLs from your own setup**:
in issues, logs, screenshots or test files.

## Making a change

1. Fork the repo and make your change on a branch.
2. Set up and run the tests (they use built-in fake printers; no real printer needed):
   ```sh
   python -m venv .venv
   .venv/bin/pip install -r requirements-dev.txt      # Windows: .\.venv\Scripts\pip ...
   .venv/bin/python -m pytest -q
   ```
   Screen tests (every view, popup and menu in a real browser, both looks, every width; CI runs them too):
   ```sh
   .venv/bin/pip install playwright && .venv/bin/python -m playwright install chromium
   PF_UI_TESTS=1 .venv/bin/python -m pytest tests/ui -q
   ```
3. Add a test for what you changed. Tests run against the fakes in `tests/fakes/` and the real (anonymized)
   printer dumps in `tests/fixtures/`.
4. Open a pull request and say what it changes and how you checked it. Every pull request is reviewed before it
   is merged.

## How the code is laid out

See "Project layout" in the README. The one rule worth knowing first: printers that share a **protocol** get a
family base class with a child class per model; shared **transports** (MQTT, HTTP, …) are helpers, not parent
classes.

New printer support is very welcome. A status dump from the real printer (with serials and addresses replaced)
makes it much easier to review.

By contributing you agree your work is released under the project's [MIT license](LICENSE).
