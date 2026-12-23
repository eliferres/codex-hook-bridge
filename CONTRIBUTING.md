# Contributing

Useful changes:

- A Codex tool or payload shape the bridge does not translate yet. Include
  the payload as Codex sent it (redact what you must) and the Claude Code
  tool call it amounts to.
- A shell command that writes a file without the bridge reporting a `Write`
  for it, or one reported as a write that writes nothing.
- A Claude Code hook that behaves differently under the bridge than under
  Claude Code, with the hook's output and what each side did with it.
- Anything the README claims that turns out not to be true.

Ground rules: the package stays standard-library only and runs on Python
3.9. Every translation ships with a test that feeds a Codex payload in and
asserts the exact Claude Code payloads out, and every hook a test or the demo
runs is a one-line command or a small script in the repository.

Run the suite with `python -m unittest discover -s tests -v`. CI also runs
`ruff check .`, `ruff format --check .`, strict `mypy` and a coverage floor.
`pip install --group dev` installs the pinned versions it uses; that needs
Python 3.11 and pip 25.1 or newer. Their settings are in `pyproject.toml`.

If a change alters what the demo prints, regenerate the transcript with
`UPDATE_DEMO_TRANSCRIPT=1 python -m unittest discover -s tests -p test_demo_transcript.py`,
never by hand, and say so in the pull request. The picture in
`demo/terminal.svg` is redrawn from the transcript by the maintainer, and its
test fails until then, which is expected on such a pull request.
