# Daily Codex comparison

I ran each question in a fresh, read-only Codex CLI session with GPT-5.6 Luna at medium reasoning. The questions asked how to start the combined app and how Apprentice restores saved state and handles write failures. Each run had to answer with source citations. I counted final CLI usage across the entire session, including follow-up searches, denied read attempts, reasoning, and the final answer. Reasoning is included in output and is counted once.

| Task | Mode | Codex input | Cached input included | Codex output | Worker tokens | Total tokens | Estimated Codex API cost |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Startup | Normal Codex | 138,282 | 113,183 | 1,246 | 0 | 139,528 | $0.008779 |
| Startup | EDITH Context | 117,501 | 98,810 | 1,104 | 0 | 118,605 | $0.007039 |
| Startup | CodexSaver | 84,118 | 65,810 | 774 | 5,302 | 90,194 | $0.005907 |
| State recovery | Normal Codex | 162,962 | 141,825 | 1,217 | 0 | 164,179 | $0.008524 |
| State recovery | EDITH Context | 150,789 | 135,601 | 1,565 | 0 | 152,354 | $0.007628 |
| State recovery | CodexSaver with Codex fallback | 71,965 | 48,713 | 1,027 | 0 | 72,992 | $0.006857 |

Normal Codex totaled 303,707 tokens and approximately $0.01730 at public API rates. EDITH totaled 270,959 tokens and approximately $0.01467, reductions of 10.8% and 15.2% respectively. CodexSaver totaled 163,186 tokens and approximately $0.01276 for the Codex portion. The NVIDIA worker cost is unavailable. It ran on the startup question and CodexSaver returned the state-recovery question to Codex without a worker call.

These are API-equivalent estimates for Codex usage observed under a ChatGPT subscription. Actual subscription charges and NVIDIA billing were unavailable. Each arm ran once per question, and cached-input rates and tool choices varied. The questions produced the requested facts, but the forced EDITH state-recovery answer misspelled the `apprentice` directory in its citations. Use exact source paths when verifying findings. [GPT-5.6 Luna pricing](https://developers.openai.com/api/docs/models/gpt-5.6-luna).

The local automatic rule uses EDITH only as the first search when a cross-file task has no known source files. For a known file, a simple lookup, or an exact identifier, Codex uses a targeted read or `rg`. The rule scopes EDITH to the approved workspace, caps the first response at 2,800 characters, and avoids calling both helpers for the same discovery step.

I checked the rule in two fresh sessions without naming either tool in the prompts. The README lookup skipped EDITH and used 68,088 tokens at an estimated $0.00358. That prompt named README.md up front, so it is a routing check. The state-recovery run called EDITH automatically and used 201,358 tokens at an estimated $0.01009. Its subsequent searches, including a declined PowerShell command and a failed search, took it above the normal run for that question. Automatic selection worked in both checks, and follow-up reads can still erase the initial savings.
