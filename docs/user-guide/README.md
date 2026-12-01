# Using MAP

MAP takes a goal, plans the work, hands each step to a specialised AI agent, checks the
result, and gives you a report you can download. You stay in control: you can review the plan
before anything runs, and nothing sensitive happens without your approval.

## Sign in

Create an account with your name, email and a password of at least 12 characters, then sign
in. You stay signed in when you reload the page. **Settings > Signed-in sessions** lists every
device you are signed in on, and you can sign any of them out. Changing your password signs out
all your other sessions.

## Start a task (New task)

1. **Goal**: say what you want in plain words, for example *"Analyse the attached sales file
   and tell me which regions grew fastest."* (at least 10 characters).
2. **Instructions** (optional): audience, tone, what to include or leave out.
3. **Files**: upload new files, or tick files you uploaded before. Every file is scanned and
   processed first, and you can attach it once it shows **Ready**. Supported files: PDF,
   Word, Excel, CSV, JSON, text and Markdown, images, source code, and ZIP archives (their
   files are unpacked and checked one by one).
4. **Result formats**: PDF, Word, CSV and/or JSON.
5. **Let me approve the plan before work starts** is on by default. Leave it on if you
   want to see the plan first.

Press **Start task**. You land on the task page.

## Watch it work (task page)

- **Waiting for you** shows anything that needs your decision.
  - **Plan approval** shows the plan and what it will do. Approve to start, or reject to
    stop. To try again with different instructions, use **Run again**.
  - **Tool approvals** appear when an agent wants to do something sensitive. The card
    shows the exact action, its parameters and the risk. Add a comment if you like, then
    Approve or Reject. Requests expire if nobody answers.
- **Plan** shows the steps in stages. Steps in the same stage run in parallel. Each step
  shows its agent, what it is doing and its status: ■ done, □ waiting or running, ✕ failed.
  A step that fails for a temporary reason is retried a limited number of times.
- **Activity** is the live log. It updates by itself and reconnects if the connection drops.
- **Cancel task** stops a running task within a few seconds.

If verification finds a problem, MAP sends the specific steps back with instructions to fix
them, at most twice. Steps that were replaced are listed under *replaced by repairs*.

## Read and download the result (Results)

A result is delivered only if the **Verification agent** passed it. The result page shows:

- the report: summary, sections with charts, recommendations, limitations, and **Sources**.
  Every statement links to its claim (for example `[C1]`), and every claim lists its
  evidence: the file and passage, the computation, or the web page.
- **Verification**: each acceptance criterion with its verdict.
- **Downloads**: the files you chose. **Make another copy as** creates another format
  later; these copies are kept for 30 days.

If a run could not be verified, its draft is still visible, clearly marked *not delivered*,
so you can see what went wrong. Drafts cannot be exported. Use **Run again** on the task.

**Results** lists your delivered reports, newest first. Tick *Include drafts* to see the
others too.

## Other pages

- **Tasks**: every task you created, with search and a status filter. A task keeps each
  run, so you can switch between runs on its page.
- **Approvals**: every decision waiting for you, across all tasks. The count next to
  *Approvals* in the menu shows how many.
- **Agents**: the nine agents, what each one does, which tools it may use, and whether it
  is available on this installation (for example, the Research Agent needs a search key).
- **Knowledge**: your file library. Upload, search and delete files here.
- **Settings**: your name, password and signed-in sessions.

## Privacy

Your tasks, files, results and approvals are visible only to you. This is enforced by the
API and again by the database itself. Files are downloaded through your signed-in session,
never through public links.

## When something goes wrong

Error messages include a **request id**. Send it to your administrator, who can find the
exact server log entry with it.
