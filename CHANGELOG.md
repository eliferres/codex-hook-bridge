# Changelog

All notable changes to this project are documented in this file, in the format of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Shell writes are read behind `find -exec`, `trap` and `repeat`, in the names that `xargs` is given, in a function in the folder it is called from, and in a script that reaches a shell through a pipe, a heredoc, `<<<` or `<( ... )`.
- `sort -o`, `patch FILE`, `sponge`, `shred`, `tar -cf`, `curl --output-dir`, a page that `wget` saves under its own name, and `wget -P` count as writes, and so do programs behind `arch`, `builtin`, `busybox`, `caffeinate`, `ionice`, `nocorrect`, `noglob` and `setsid`, or in the folder that `env -C` and `sudo -D` name.
- In code mode, a command is read however the script reaches its tool (`tools["exec_command"]`, `exec_command?.(`, or taken out of `tools` first). So are text typed into a running command and a patch put together from strings.
- A handler with `args` runs without a shell, and a hook that fails refuses the call when its handler sets `"onFailure": "block"`, both as in Claude Code.
- `parity` knows the `Interrupt` and `PreSkillShellCommand` events.
- Type hints ship with the package (`py.typed`).

### Changed

- The project is the folder the bridge runs in, which under Codex is the folder the session started in. It used to be the folder of the call. A call made in another folder then missed the project's hooks, and hooks found in that folder ran instead.
- A shell command is read into its words, groups, loops and functions and followed from start to end, for bash and for zsh. The bridge used to search a copy of the text with its quotes blanked.
- A copy into a folder is reported as the file it makes there: `cp a.txt docs` is `docs/a.txt`, no longer `docs`. A write through a link to a file is reported under both names, as one through a link to a folder already was.
- A command is refused, with its reason, when it nests 40 deep or more, holds too many quotes that never close, stands for more than 1,024 names at once, or comes to more work through its loops, functions, wildcards and lists than the bridge does for one call.
- A code-mode script over 1,000,000 characters is refused, as a command already was.
- Up to 64 hooks run at once, and the others wait for a turn. A call is refused when the time runs out before those have answered.
- `--budget` covers reading the payload, the settings and the session log too. A payload that never ends used to hold the bridge until Codex stopped it.
- `--event` names the event only when the payload does not.
- An accept file with a value of the wrong type, an entry without a reason or two entries for one route is an error.
- `parity` shows a handler with `args` with its arguments, which is also how an accept file names it.
- `translate` prints a command of several lines on one line, and `translate`, `parity` and the bridge's own messages print control characters as escapes.
- The copies of session logs are open to their owner only, those that 0.1.0 made included, and so are the folders made for new ones.
- `continue: false` on `SessionStart` ends the turn, as in Claude Code. It was shown as a warning.
- A hook's output is read for 10 seconds at most after the hook has ended, as in Claude Code, and a hook that has said nothing by then is named in a warning. It used to be read until the hook's timeout.

### Fixed

- A refusal counts when the hook leaves a child behind that holds its output or prints something after the hook's JSON, gives no reason, starts its JSON with a byte order mark, puts a very long number in it, or has a timeout below zero. In each case the call went ahead.
- A refusal counts when another hook of the same call cannot be started, has a timeout too long for a clock, or prints JSON nested too deep to read. Each of these ended the bridge, and the call went ahead.
- A hook that fails, and a settings file that is skipped, are named in a warning when the call goes ahead. They were named on stderr only, which Codex shows for a refusal and not then.
- A hook that writes without end no longer holds up the call, and more hooks than the process may have files open all get their turn.
- A payload that is not UTF-8, or that holds half of a surrogate pair or a very long number, meets its hooks, and one nested too deep to read is refused. Each used to end the bridge, and the call went ahead.
- The path of a shell write is filled in from the command itself: variables it sets, `$PWD`, `$OLDPWD`, `$(pwd)`, `$(echo ...)`, defaults such as `${NAME:-text}`, arguments, loop variables, `~`, brace lists, wildcards and `$'...'`. Each was reported as written, so a guard on the real path missed it.
- `>& f`, `>! f`, a file named by a number, as in `touch 1.txt`, and a redirect inside a heredoc's `$( ... )` are found.
- A `cd` in a function moves what follows the call, `cd none && true; echo x > f` counts the folder the command started in, and `cd -`, `pushd` without a folder and a `cd` into a folder that the command has removed are followed.
- Text that writes nothing no longer reads as a write: `[[ a > b ]]`, `(( a > b ))`, `echo a \> b`, a heredoc that ends in `'END-1'` or `\EOF`, `git restore --staged`, and `tar -tf a.tar -C sub`.
- The content of a Write is what the command writes for `mv`, for a copy behind a wrapper or with `-t`, for `printf`, and for a line such as `echo KEY=1`.
- A call runs in the folder it names itself, in code mode too, and a command that comes as a bare list of words is read.
- In code mode, a string holds what JavaScript makes of it, with its escapes, and a command put together from several parts is passed on as the code that makes it. Its first part was taken for all of it.
- An indented `*** End Patch` among the lines of an update no longer cuts short a patch that the shell applies.
- A patch that a script indents is read like any other. The content of its files was empty or wrong, and a file after an update was not named.
- A blank line after `*** End of File`, the second of two carriage returns and an indented `*** End Patch` are no longer taken for the content of a patched file.
- A bridge that a signal interrupts while its hooks run stops them and refuses the call. It used to leave them running.
- The exit code reaches Codex when stdout or stderr is closed. An option put before the word `hook` by mistake ends in exit 1, where exit 2 refused every call.
- A `Stop` or `SubagentStop` hook whose script is missing no longer keeps the session from ending.
- A hook that gives both context and a message has both shown, and a hook whose JSON does not parse is named. The message was dropped, and the broken JSON was taken for plain text.
- A handler without a command is named, and one whose `type` is null runs. Both were skipped without a word.
- A project's settings file that is a pipe or a device no longer stops the bridge from ever answering. One that starts with a byte order mark is read, and one that may not be read is named.
- `python3 -m codex_hook_bridge` no longer runs a `json.py` it finds in the project.
- `parity` counts an MCP matcher as reached when it starts with `^` or stands beside another tool, and reports a handler that has nothing to run.
- One odd row in a session log, or a damaged progress file, no longer means there is no copy. A log rewritten in place is copied from the start.
- A hook that reads a copy while it is refreshed finds every row, and an earlier shell call given as a list of words reads as one command.
- A disk without file locks no longer costs five seconds on every call.
- The clean-up of old copies leaves alone a copy in use, a file behind a link, and a file that a changed progress file points to.

## [0.1.0] - 2026-10-02

### Added

- `codex-hook-bridge hook`, run by Codex as a hook, which runs your Claude Code hooks over each Codex call and returns their verdicts in the shape Codex expects for that event; a `continue: false` from a `Stop` or `SubagentStop` hook passes through as itself.
- Codex shell calls reach `Bash` hooks, and every file a shell command writes also reaches `Write` hooks, resolved in the folder any `cd` in the command moved to, including writes behind `bash -lc`, `eval`, `timeout`, `stdbuf`, keywords such as `do` and `!`, subshells, `$( ... )`, `cp -t` and clustered options such as `curl -sSo` and `wget -qO`, with curl's header and cookie files and `-O` downloads and wget's log files; each path `git restore` puts back reaches both `Write` and `Edit` hooks, in the folder any `git -C` names. The folder `tar -C` or `unzip -d` extracts into is reported both with and without a trailing slash, and a written path given with a trailing slash keeps it. A `local_shell` command given as `action.command` is read, and resolved in its `action.working_directory`, and an argv command is joined with shell quoting.
- An `apply_patch` reaches your file hooks file by file, read the way Codex reads it (indented headers, lines split on newline only): `Write` for an added file, one `Edit` per hunk of an updated one, `rm` and `mv` as `Bash` for deletes and renames. Every patch inside a shell command is read, in the folder any `cd` before it moved to, inside a `bash -c` script or `eval` too; a `cd` inside quotes, in a subshell, `$( ... )` or backquoted command that has closed, in a pipeline or in a list sent to the background does not count; one into a folder that does not exist, followed by `;`, a newline or `||`, counts both the old and the new folder, a folder made by an earlier `mkdir` counting as existing; and one whose folder is only known when it runs (`$PWD`, `-`, a command's output) keeps every folder the command has been in. A `cd` resolves its folder by name, as bash's logical cd does, unless `-P` is given. `pushd DIR` and `popd` are followed like `cd`; any other `pushd` or `popd` keeps every folder seen. All of this applies to shell writes too. A `..` after a symlinked folder resolves to where the file really lands. Any file payload whose path runs through a symlinked folder is also sent a second time with its real path, tagged `real-path`, so a guard on either form sees it. A patch whose body is under a field the bridge does not read passes through as `apply_patch`.
- Every matching hook, a `*` or empty matcher included, runs once on each payload a Codex call becomes, all in parallel within one time budget.
- Code-mode scripts, image views, web searches, user questions, subagent spawns, subagent messages and MCP tools are translated to their Claude Code counterparts.
- Hooks are read from the user, project and local Claude Code settings files, merged the way Claude Code merges them, with `--settings` to name files instead and `--project-dir` to set the project folder hooks see as `CLAUDE_PROJECT_DIR`. In hook mode a settings file that exists but is malformed is skipped on its own and named on stderr, and every other file's hooks still run; `parity` treats it as an error.
- Hooks that read `transcript_path` get a Claude Code shaped copy of the Codex session log; copies the bridge wrote are pruned after 30 days unwritten, and nothing else in the folder is touched.
- Shell commands are read in one pass, in time proportional to their length, a `<<` inside `$(( ))` or `(( ))` read as a shift, not a heredoc; a command over 1,000,000 characters, a chain of `cd`s past a 4,096-character path, `bash -c` and `eval` nested more than 16 deep, or more than 16 folders a command may be in after `cd`s that may fail, is refused with a plain reason when any hook is set for the event, rather than let through unread.
- In hook mode the bridge's own problems (a bad option, a `--settings` file that does not exist, an internal error) are one line on stderr with exit 1, so they never read to Codex as a refusal; a hook that cannot start, and a matcher Python's `re` cannot evaluate, are named on stderr.
- `codex-hook-bridge translate` prints the Claude Code payloads a Codex payload becomes, without running anything.
- `codex-hook-bridge parity` lists every hook route with whether Codex can reach it and why not, and exits 1 on any route nobody accounted for or whose `timeout` is longer than the bridge's budget (`--budget`, as for `hook`); `--accept` takes a file of known exceptions, `--json` prints the report as JSON, and the report states that managed-policy and plugin hooks are not read.
