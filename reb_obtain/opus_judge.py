#!/usr/bin/env python3
"""opus_judge.py -- Opus 5.5 as the decision maker of the hold version (2026-11-24, docs 8.34).

decide(packet) sends one decision packet (hold_notes2.packet_text) to Opus 5.5 through the Claude Code command line in print
mode and returns the notes to deliver. The call has no tools, no connectors, no skills and no user settings, and runs in an
empty directory, so the fixed overhead is under 1,000 tokens (measured 933; the older ~/.local/bin/claude added about
48,000 and did not know the model id). A failed or late call delivers nothing.
"""
import os, re, json, time, subprocess
import rc_paths

def _bin():
    """the newest command-line binary that ships with the editor extension (the extension updates itself and the old
    folder is removed, as on 11-25 when 2.1.330 became 2.1.332)"""
    import glob
    def ver(p):
        m = re.search(r'claude-code-(\d+)\.(\d+)\.(\d+)', p)
        return tuple(int(x) for x in m.groups()) if m else (0,)
    c = glob.glob(os.path.expanduser('~/.vscode-server/extensions/anthropic.claude-code-*-linux-x64/resources/native-binary/claude'))
    return max(c, key=ver) if c else 'claude'


class _Bin(str):
    pass


BIN = _bin()
MODEL = 'claude-opus-5-5'
CWD = rc_paths.RUNS + '/plugin_gateway/opus_cwd'
TIMEOUT = 300
SYSTEM = '''You decide which notes a coding agent is shown. A coding agent works on a task in a real repository. Before the task, a note store was built for the repository: facts about its source files. When the agent issues a command that changes or creates a source file for the first time, the notes linked to that command are collected, and you pick which of them the agent sees before the command runs. The packet you receive is one such moment. It holds only what was known then: the task statement, the start page the agent was given, what the agent did before (commands and cut outputs), the command it is about to run, and the linked notes.

Deliver a note only when all three hold:
1. The note states how existing code, an existing test, a registry or a convention behaves.
2. The command as written goes against it, or leaves out something the note shows is required, or the agent's own words show it is about to rely on an assumption the note contradicts.
3. Nothing in the packet shows the agent already knows it. If the code was on its screen and the command agrees with the note, it knows.

Do not deliver a note that only confirms what the command already does. Do not deliver a note because it is about the same file or topic. A delivered note costs the agent a step and some attention, and an agent that gets unneeded notes learns to ignore them. A missed note that the change contradicts can cost the whole task. At most steps the right decision is to deliver nothing.

Read the command itself closely. Long commands are edits; the conflict or the omission, if there is one, is in their text.

Limits: at most 4 notes when the packet says this is the first change of the run, at most 2 otherwise. Fewer is better. Zero is a normal answer.

Reply with one JSON object and nothing else:
{"deliver": [{"ref": "<the six-character code in square brackets at the start of the note line>", "why": "<one sentence: what in the command goes against the note or what it leaves out>"}]}
For no delivery reply {"deliver": []}.'''


def decide(packet):
    """-> ([{'ref', 'why'}], {'secs', 'tokens', 'out_tokens', 'cost', 'error'})"""
    os.makedirs(CWD, exist_ok=True)
    mcp = CWD + '/empty_mcp.json'
    if not os.path.exists(mcp):
        open(mcp, 'w').write('{"mcpServers":{}}')
    t0 = time.time(); meta = dict(secs=0.0, tokens=0, out_tokens=0, cost=0.0, error=None)
    try:
        r = subprocess.run([_bin(), '-p', '--model', MODEL, '--tools', '', '--strict-mcp-config', '--mcp-config', mcp, '--disable-slash-commands',
                            '--exclude-dynamic-system-prompt-sections', '--setting-sources', 'local', '--no-chrome', '--no-session-persistence',
                            '--output-format', 'json', '--system-prompt', SYSTEM],
                           input=packet, capture_output=True, text=True, timeout=TIMEOUT, cwd=CWD)
        d = json.loads(r.stdout)
        u = d.get('usage') or {}
        meta.update(tokens=(u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0) + (u.get('cache_read_input_tokens') or 0),
                    out_tokens=u.get('output_tokens') or 0, cost=d.get('total_cost_usd') or 0.0)
        if d.get('is_error'):
            meta['error'] = 'cli_error'
            return [], meta
        m = re.search(r'\{.*\}', d.get('result') or '', re.S)
        out = json.loads(m.group(0)).get('deliver') or []
        picks = [dict(ref=str(x.get('ref')).strip('[] '), why=str(x.get('why') or '')[:400]) for x in out if isinstance(x, dict) and x.get('ref')]
        return picks, meta
    except subprocess.TimeoutExpired:
        meta['error'] = 'timeout'
    except Exception as e:
        meta['error'] = type(e).__name__
    finally:
        meta['secs'] = round(time.time() - t0, 1)
    return [], meta


if __name__ == '__main__':
    import sys
    picks, meta = decide(open(sys.argv[1]).read())
    print(json.dumps(picks, indent=1)); print(meta)
