# codex-hook-bridge

Run the hooks you already wrote for Claude Code under OpenAI's Codex CLI, without rewriting them.

[![ci](https://github.com/eliferres/codex-hook-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/eliferres/codex-hook-bridge/actions/workflows/ci.yml)
![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)
![dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

<img src="demo/terminal.svg" width="660" alt="Terminal session showing codex-hook-bridge splitting a Codex patch into one Edit and one Write, refusing that patch because a Claude Code hook denies the .env write, refusing a publish command through an exit-2 hook, and ending on a parity report of five routes with one unaccounted, exit 1.">

The [fde-agent-skills](https://github.com/eliferres/fde-agent-skills) library documents the working methods behind this tool and its sibling tools as agent skills.

## What it does

Installed as a Codex hook, it turns each Codex action into the Claude Code
tool calls it amounts to, runs your existing hook commands over them, and
hands their verdicts back to Codex.

## Ten seconds to a verdict

```bash
pipx install git+https://github.com/eliferres/codex-hook-bridge
codex-hook-bridge parity
```

`parity` reads the same settings files Claude Code reads in the current
directory (`~/.claude/settings.json`, `.claude/settings.json`,
`.claude/settings.local.json`) and tells you which of those hooks a Codex
session can reach. Hooks from managed policy settings and plugins are not
read; see Limitations. It is not on PyPI; install from the repository as above.

To try it on the demo instead, clone and run it from the checkout:

```bash
git clone https://github.com/eliferres/codex-hook-bridge.git
cd codex-hook-bridge
python3 -m codex_hook_bridge hook --settings demo/settings.json < demo/payloads/publish.json
echo "exit $?"
```

That prints `publishing is done by the release workflow, not by hand` and
exit 2: the payload is a Codex shell call running `npm publish`, and
`demo/hooks/no_publish.py` is an ordinary Claude Code `PreToolUse` hook on
`Bash` that refuses it. Python 3.9+, standard library only.

### Wire it into Codex

Add the bridge to `~/.codex/hooks.json` (or a project's `.codex/hooks.json`)
once per event. Leave out `matcher` so every call reaches the bridge; your
Claude Code matchers decide what runs.

```json
{
  "hooks": {
    "PreToolUse":       [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "PostToolUse":      [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "SessionStart":     [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "Stop":             [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "SubagentStart":    [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "SubagentStop":     [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "PreCompact":       [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "PostCompact":      [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 30}]}],
    "SessionEnd":       [{"hooks": [{"type": "command", "command": "codex-hook-bridge hook", "timeout": 3}]}]
  }
}
```

Codex asks you to review and trust a new hook before it runs it: open
`/hooks` in the CLI once after adding these. The bridge itself runs on macOS
and Linux.

## What a Codex call becomes

Codex reports the event name in the payload, so one command serves every
event. Tool events are translated first; each row below is one translation.

| Codex call | Claude Code payload(s) | Why |
|---|---|---|
| shell (`Bash`, `exec_command`, `shell`, `local_shell`) and what is typed into a running command (`write_stdin`) | `Bash` with the command, plus one `Write` per file the command writes (for each path `git restore` puts back, both a `Write` and an `Edit`, with no content) | On Codex the shell is a file-writing tool too: `sed -i`, `>`, `tee`, `cp`, `curl -o` and the rest should meet the hooks that guard paths |
| `apply_patch` | one `Write` per added file, `Edit` per hunk of an updated file, `Bash` `rm` per deleted file, `Bash` `mv` per rename; a body under a field the bridge does not read passes through as `apply_patch` | A patch touches many files at once; Claude Code's file hooks judge one file per call |
| code mode (`exec`) | each `exec_command`, `write_stdin` and `apply_patch` call in the script, as above, plus a `Write` per `fs.writeFile`, `appendFile` or `createWriteStream`. A command that is not written as one string reaches `Bash` as the code that makes it, a path that is not gets a placeholder, and a patch held in a variable is not read | The script's acts, not the script, are what a hook can judge |
| `view_image` | `Read` | Same act, same path checks |
| `web_search` | `WebSearch`, plus `WebFetch` per opened URL | Same act |
| `request_user_input` | `AskUserQuestion` | Same act |
| `spawn_agent` | `Agent` with the brief as `prompt` | Same act; Codex's own docs note `spawn_agent` also matches `Agent` |
| `send_message`, `followup_task` | `SendMessage` | Same act |
| MCP tools (`mcp__server__tool`) | unchanged | Claude Code names MCP tools the same way |
| Codex app connectors | `mcp__codex_apps__<app>__<tool>` | Hook payloads and session logs spell these two ways; one form keeps one matcher working |
| anything else | unchanged, under its Codex name | A hook matching every tool (`*`) still sees it |

Each translated payload keeps the Codex payload's other fields and adds
`codex_tool_name` (the Codex name) and, on derived payloads such as a shell
write, `codex_derived`.

When a link lies on a file's path, or the file is a link itself, its payload
is sent twice: once with the path as written, made absolute and tidied, and
once with the real path, tagged `codex_derived: "real-path"`. A guard on the
link's target sees the write, and a guard on the path as written still does
too, even where a system folder is itself a link (`/etc`, `/tmp` and `/var` on
macOS), so hooks there see each file payload twice. A `..` right after a link
is the exception: it climbs out of the link's target, so that path is resolved
to the folder it really reaches and sent once.

## Commands, exit codes, configuration

```text
codex-hook-bridge hook      [--settings FILE]... [--project-dir DIR] [--event NAME]
                            [--budget SECONDS] [--state-dir DIR]        < payload
codex-hook-bridge translate [--json]                                    < payload
codex-hook-bridge parity    [--settings FILE]... [--project-dir DIR] [--accept FILE]
                            [--budget SECONDS] [--json]
codex-hook-bridge --version
```

`hook` is the one Codex runs. Without `--settings` it merges the user file
(in `$CLAUDE_CONFIG_DIR` when set), then the project's `.claude/settings.json`
and `.claude/settings.local.json`. The project is the folder the bridge runs
in, which under Codex is the folder the session started in, so a call made in
another folder still meets the project's hooks. `--project-dir` names a
different one. All matching hooks of one call run in parallel, and reading the
call and running them takes `--budget` seconds at most (default 25, which
leaves room inside the 30-second timeout above; 2.5 on `SessionEnd`, where
Codex allows 3).

`translate` prints the Claude Code payloads a Codex payload becomes, one line
each, or in full with `--json`. It runs nothing.

`parity` lists every hook route and its status: `reached` (with what reaches
it), `unreachable` (with the reason), `over-budget`, `accepted` (with your
reason) or `unaccounted`. A route is `over-budget` when its own `timeout` is
longer than the bridge's budget (`--budget`, default 25 seconds; 2.5 on
`SessionEnd`): a hook still running then is stopped, and like any timed-out
hook it does not block, so the call proceeds as if it had allowed it. A hook
with no `timeout` set is not flagged; it simply has the budget to finish in.
An accept file is a JSON list of `{"event", "matcher", "command", "reason"}`
objects for routes you know Codex cannot reach, or that you accept may be
cut short; `command` is the text the report shows after the colon. An accepted
route that Codex can in fact reach, or one that is no longer in the settings,
is reported too. An entry without a reason, or two for the same route, make
the file an error.

| Command | Exit | Meaning |
|---|---|---|
| `hook` | 0 | proceed; any context or warning is JSON on stdout |
| `hook` | 2 | refused; the hooks' reasons are on stderr, or the bridge's own when some hook never got to judge the call (a command it cannot read in time, too little time for the hooks that had to wait, a signal while they run) |
| `hook` | 1 | the bridge itself could not run (a bad option, a `--settings` file that does not exist, a payload that is not JSON or never ends, an internal error); one line on stderr, and Codex proceeds |
| `parity` | 0 | every route reached, unreachable for a known reason, or accepted |
| `parity` | 1 | at least one route unaccounted or over budget, or the accept file has drifted |
| `parity`, `translate` | 2 | usage or configuration error, or (`translate`) a command it cannot read in time; one line on stderr |

`hook` writes its own failures as exit 1, not 2, on purpose: Codex reads exit
2 as a refusal, and on `Stop` as "keep going", so a mistyped option would
otherwise block every tool call or loop the session.

A settings file that exists but is not valid settings (broken JSON, a
malformed hooks entry) is skipped on its own, as Claude Code skips it: `hook`
names the file and the problem, the way it names a hook that failed, and still
runs every other file's hooks, so one bad file never switches off the guards
in the others. `parity` reports the same file as an error and exits 2.

Hooks run with the bridge's environment plus `CLAUDE_PROJECT_DIR` (the
project folder described above) and `CODEX_HOOK_BRIDGE=1`, which a hook can
test to behave differently under Codex. A handler with `args` runs as a
program without a shell, with `${CLAUDE_PROJECT_DIR}` filled in.

## How it works

**Verdicts are read the Claude Code way and written the Codex way.** Exit 2
blocks, using stderr. JSON `permissionDecision: "deny"`, `decision: "block"`
and `continue: false` block with their reason. `additionalContext` adds
context, and plain stdout does too on `SessionStart` and `UserPromptSubmit`.
The reply then takes the shape Codex documents for that event: exit 2 with
stderr for tool and prompt events, `{"decision": "block"}` JSON for `Stop`
and `SubagentStop` (Codex rejects plain text there), `continue: false` for
`PreCompact`, and `systemMessage` for context on events where Codex accepts
no `additionalContext`. A hook's own `continue: false` passes through as
itself on `Stop` and `SubagentStop`, because Codex reads `decision: "block"`
there as "keep going", and on `SessionStart`, where it ends the turn. Any
other refusal on `SessionStart`, and every one on `SubagentStart`,
`PostCompact` or `SessionEnd`, is shown as a warning, as Claude Code does,
because there is nothing to stop.

**`ask` becomes a refusal.** Codex parses `permissionDecision: "ask"` but does
not support it for hooks, so a hook that wants a human in the loop gets a
refusal that says so, rather than a silent pass.

**Every hook runs once per translated payload it matches**, a `*` or empty
matcher included, so a patch that touches three files is judged three times
by a hook that matches every tool. Only a duplicate goes: two handlers that
would run the same way, such as one defined in two settings files, run once
per payload, as in Claude Code.

**Matchers take the same shapes as in Claude Code**: empty or `*` matches
all; a matcher of only letters, digits, `_`, `-`, spaces, commas and `|` is a
list of literal names; anything else is an unanchored regular expression,
evaluated with Python's `re`, which differs from JavaScript's on some
patterns (see Limitations). Lifecycle events match on their own field
(`source` for `SessionStart`, `trigger` for compaction, `agent_type` for
subagents, `reason` for `SessionEnd`).

**A shell command is read the way the shell reads it.** The bridge takes a
command apart into words, redirects, groups, loops and functions, and then
follows it from start to end, as bash and zsh would run it. So the `>` in
`git commit -m "a > b"` is not a redirect, and the inside of a `$( ... )` is
read even between double quotes, because the shell runs it. On the way the
bridge keeps track of the folder, of the variables the command sets, and of
the folders it makes or removes: `V=src; cd $V && echo x > "$V.txt"` writes
`src/src.txt`. Where a step may fail or be skipped, such as a `cd` into a
folder that is not there or a branch of an `if`, both outcomes are followed,
and a file is reported in each folder it may land in. Scripts that the command
holds are read too: behind `bash -c`, `eval`, `trap`, `xargs` and
`find -exec`, or on their way into a shell through a pipe, a heredoc or
`<( ... )`. A part of a path that only the run can tell stays open in it: as
`$NAME`, or as `$(...)` for what a command prints.

Each derived `Write` carries the text the command visibly writes (what an
`echo` or `printf` prints, a heredoc body, the source file of a `cp`), so
content checks have something to read. The tests hold this reading against
real shells: they run 150 random scripts in bash and, where it is installed,
in zsh, and every file a script changes has to be one the bridge reports.

**A command that cannot be read in time is refused.** Reading a command takes
time in proportion to its length, about a second or two per million characters
and up to four for some, and that time comes out of the same budget the hooks
run in. When any hook is set for the event, a shell command is refused with
exit 2 and a one-line reason, rather than let through unread, if

- it is over 1,000,000 characters;
- it nests groups, quotes, functions or scripts 40 deep or more, or `bash -c`
  and `eval` more than 16 deep;
- it has quotes or `${` that never close, though a mark that looks like their
  end comes later, and the bridge would have to start over more than 8 times;
- its `cd`s into folders that may not exist leave more than 16 folders it
  could be in, or one leads to a path over 4,096 characters;
- a wildcard, a brace list or a function's arguments come to more than 1,024
  names, or a word opens more than 64 braces;
- its loops, functions, wildcards and lists come to more than about 50,000
  commands and names. A long command may use three more for every four
  characters.

Split such a command into shorter ones.

**Timeouts and crashes do not block**, matching Claude Code, where a hook
that times out or exits with anything but 0 or 2 is a non-blocking error
unless its handler sets `"onFailure": "block"`. On `Stop` and `SubagentStop`
a script that is missing does not block either, whatever its exit code, so a
wrong path cannot keep a session from ending. Each such hook is named on
stderr. Codex shows that for a refusal only, so when the call goes ahead the
user is told in a warning as well (at `SessionEnd` Codex shows neither). Each
hook runs in its own process group, so a timeout also stops whatever it
started there. A guard that needs longer than the budget would let calls
through when it is slow, so `parity` flags any hook whose `timeout` is longer
than the budget.

**A hook may answer through a program it starts**, as one that logs with
`exec > >(tee -a hook.log)` does. Its output is read until every program that
holds it has closed it, for up to 10 seconds after the hook itself has ended,
as in Claude Code. A refusal in JSON counts even when such a program prints
something after it, which would hide it from Claude Code. A program that is
meant to go on running, such as a server, should have its own output redirected.
Otherwise each call waits those 10 seconds, and a warning names the hook if it
has said nothing by then. Claude Code blocks a call when the hook that leaves
its output open has said `allow`. The bridge lets it go ahead, because it never
passes an `allow` on.

**A call that some hook never got to judge is refused.** Up to 64 hooks run at
once, and the others wait for a turn. When the budget ends before the ones
that had to wait have answered, or a signal interrupts the bridge while its
hooks run, the call is refused with a line that says so. A signal that comes
before that ends the bridge, and Codex lets the call go ahead. On `Stop` and
`SubagentStop`, where a refusal means "keep going", the bridge never refuses
on its own account.

**Transcripts are converted.** Hooks that open `transcript_path` expect
Claude Code's JSON-lines rows. The bridge keeps a converted copy of the Codex
session log under `$XDG_STATE_HOME/codex-hook-bridge/transcripts` (or
`--state-dir`), refreshed incrementally, and passes that path instead. Only
you can read the copies. Token usage is mapped so input plus cache read equals
Codex's own input count. Copies not written for 30 days are deleted the next
time any copy is written. Only a copy named by one of the bridge's own marked
sidecar files is ever deleted, so other files in a shared `--state-dir` are
left alone.

## Limitations

- **Claude Code events with no Codex counterpart never fire under Codex:**
  `Notification`, `PermissionDenied`, `PostToolUseFailure`, `PostToolBatch`,
  `Setup`, `InstructionsLoaded`, `UserPromptExpansion`,
  `PreSkillShellCommand`, `MessageDisplay`, `StopFailure`, `TeammateIdle`,
  `TaskCreated`, `TaskCompleted`, `ConfigChange`, `CwdChanged`,
  `DirectoryAdded`, `FileChanged`, `WorktreeCreate`, `WorktreeRemove`,
  `PreModelSwitch`, `PostModelSwitch`, `Elicitation`, `ElicitationResult`.
  Codex does fire `PermissionRequest` and `Interrupt`, but the bridge carries
  neither approval decisions nor interrupts.
- **Claude Code tools with no Codex twin:** `Glob` and `Grep` (Codex searches
  through the shell, so those calls reach `Bash` hooks), `PowerShell`,
  `NotebookEdit` (notebook edits arrive as `apply_patch`), `ExitPlanMode`,
  `Skill`, `TodoWrite` and `Workflow`. A matcher naming the retired
  `MultiEdit` tool sees nothing either: each patch hunk arrives as an `Edit`.
  `parity` names each with its reason.
- **macOS and Linux only.** The bridge locks the transcript copy with `fcntl`
  and stops timed-out hooks by process group, neither of which exists on
  Windows, so it does not run there even though Codex hooks can.
- **An unreadable subagent brief is passed on as is.** When Codex hands the
  hook an encrypted or empty `spawn_agent` message, `Agent` hooks receive
  that text as `prompt`; a hook that checks briefs should treat an
  unreadable one as its own decision to make.
- **Settings files only.** Claude Code also runs hooks from managed policy
  settings, enabled plugins and skill or subagent frontmatter. The bridge
  reads none of those, so they neither run under Codex nor appear in
  `parity`, which says so on its last line.
- **Only `command` hooks run.** `http`, `mcp_tool`, `prompt` and `agent`
  handlers are skipped, and `parity` says so. The handler-level `if` field is
  not evaluated, so a hook narrowed with `if` runs on every call its matcher
  selects. `async` is not honoured either: the call waits for such a hook, and
  its refusal counts. Every command runs in bash (or `sh` where there is no
  bash), whatever `shell` says.
- **A hook cannot rewrite a Codex call.** `updatedInput` from a Claude Code
  hook is ignored: the payload it would rewrite is a translation, and there is
  no faithful way to map an edited `Write` back into an `apply_patch` body.
- **Shell write detection is a reading of the command text**, not a sandbox.
  It knows redirects and these programs: `cp`, `mv`, `ln`, `install`, `rsync`,
  `ditto`, `tee`, `sponge`, `touch`, `truncate`, `shred`, `dd`, `patch`,
  `sort -o`, `sed -i`, `perl -i`, `ruby -i`, `curl -o/-O/-D/-c`,
  `wget`, `tar -C`, `tar -cf`, `unzip -d`, `git checkout --` and
  `git restore`, in clustered spellings such as `curl -sSo` and behind
  wrappers such as `sudo`, `env` and `timeout`. The folder of `tar -C` and
  `unzip -d` is reported with and without a trailing slash, and a folder copied
  or moved whole is reported as that folder. It does not see
  - what a program or a script file does that the command only starts;
  - the files that only a patch names, as with `patch -p1 < fix.patch`, where
    `patch a.txt < fix.patch` is seen;
  - other `git` commands, an archive unpacked without `-C` or `-d`, and files
    that curl and wget write under other options;
  - commands behind an alias, `env -S`, or a program that starts others and is
    not listed here, such as `watch`, `parallel` or `ssh`;
  - what `CDPATH` and shell options such as `nullglob` and `globstar` change,
    or a `PWD` or `OLDPWD` that the command sets itself.
- **The disk is looked at before the command starts.** Of what the command
  itself changes there, only the folders count that `mkdir` makes and that
  `rm`, `rmdir` or `mv` takes away. So the files it makes are not among those a
  wildcard matches: `tar xf a.tar; sed -i s/a/b/ *.txt` reports the `.txt`
  files that were there or, without one, `*.txt`. A write through a link that
  the command itself makes is reported under the name of the link.
- **What the command does not show stays open in a path.** A variable that it
  does not set (only `HOME` and `TMPDIR` are looked up) or that `read` fills,
  an array element, `$#` and `${NAME%...}` are left as written. The output of
  a command is left as `$(...)`, unless the command is `pwd` or an `echo`,
  `printf` or `cat` shown in full, and so is `$(( ... ))`. `${NAME:=text}`
  counts as `${NAME:-text}`. The files of `find -exec` appear as `$(...)` in
  each folder the search starts from, and a loop over more than 100 words is
  followed with its variable unknown. A guard should decide for itself what it
  makes of a `$` in a path.
- **Long files are not shown.** The `Write` for a `cp` or a `cat` carries no
  text from its sources when one of them is over 200,000 bytes, or when the
  files that the command joins come to more than 3,000,000 characters. The file
  it writes is reported either way, so a guard on the path still sees it.
- **In a script, a patch ends at the `*** End Patch` that is indented like the
  rest of it.** One indented otherwise, with indented code right after it, is
  taken for a line of the file that the patch updates. Another patch in that
  script, indented further than the first, is then missed.
- **bash and zsh do not agree on everything**, and the bridge reports what
  either of them would write. On a few rare forms it takes one reading only:
  `>! f`, `{a..c..2}`, `$"f"`, the escapes in `$'...'`, a function without a
  name, a wildcard as the value of an option such as `sort -o`, a heredoc
  inside `$( ... )` whose text holds a `)` without its `(` (macOS's bash 3.2
  ends the `$( ... )` there and runs the rest), and text that only one of the
  two shells accepts. `sh` is read as bash, so a brace list handed to another
  `sh`, such as dash, is taken for a list there too.
- **A function called through ten or more others** is read in the folder where
  it is defined, not in the one it is called from.
- **Relative paths resolve against the folder of the call:** the one the call
  names, or else the payload's `cwd`. Codex 0.166 and later put the folder a
  command runs in there. Earlier releases put the session's folder there, so a
  command run in a subfolder that writes `notes.txt` is reported as the session
  folder's `notes.txt`. A `cd`, `pushd` or `popd` inside the command itself is
  followed, for patches and shell writes alike. One that runs in a subshell
  moves nothing after it: inside `( ... )`, `$( ... )` or backquotes, or in a
  list sent to the background with `&`. After one in a pipeline both folders
  count, as zsh runs the last command of a pipeline in the shell itself. One
  into a folder that is not there, followed by `;`, a newline or `||` rather
  than `&&`, may fail while the next command still runs, so what follows is
  reported under both folders; a folder that an earlier `mkdir` makes counts as
  there. One whose folder is only known when it runs, such as
  `cd "$(git rev-parse --show-toplevel)"`, may lead to any folder the command
  has been in, the one it started in included. `cd` goes by name, as in the
  shell: `cd link/..` climbs back out of the link, unless `-P` is given.
- **Codex reaches only what it hooks.** It runs no hook before it types into a
  running command, since that command met its hooks when it started; none for a
  code-mode script, only for the calls the script makes; and none for hosted
  tools such as its built-in web search. The rows for `write_stdin`, `exec` and
  `web_search` apply only where Codex does send the call. Codex also notes that
  some specialized tool paths can opt out of hooks.
- **Project settings come from the folder the session started in.** Codex
  runs hooks there, and the bridge looks for `.claude/` in that folder only.
  Start Codex in a subdirectory and the project root's `.claude/` is not read,
  unless you pass `--project-dir`.
- **The transcript format is not a stable interface** on either side. The
  converter follows the shapes Codex writes today and fails open: on any
  error, hooks get the original path.
- **Matcher regular expressions run on Python's `re`**, not JavaScript's
  `RegExp`. They agree on the patterns matchers use in practice (`|`, `.*`,
  `^`, `$`, character classes) and differ on rarer syntax.

References: the Claude Code
[hooks reference](https://code.claude.com/docs/en/hooks) for input fields,
exit codes and JSON decisions, and the Codex
[hooks documentation](https://developers.openai.com/codex/hooks) for its
events, payloads and reply shapes.

Contributions: see [CONTRIBUTING.md](CONTRIBUTING.md). MIT licensed, see [LICENSE](LICENSE).
