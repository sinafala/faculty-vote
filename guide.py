"""
guide.py — what the person running a vote does, step by step: the one place for that text.

The window shows it tab by tab (a "Guide me through this tab" button on each tab, and Show
the guide, which shows or hides the guide on every tab), the "Begin a new vote" dialog shows its
part, and the one-page Quick Guide shipped with the program is made from it. So the three
always agree. Nothing here imports tkinter.

A step is a short title (the Quick Guide's line) and a sentence or two. It may name the
session step it completes (session.STEPS), so the guide can mark it done or next from the
vote's own record, and the button or box it is about (a key of the window's buttons or
fields), which the window points to. A step marked `before` is something to prepare before
the tab is used: the voter list before the Voters tab, the credentials before the Start tab.
"""
from __future__ import annotations

import html
from dataclasses import dataclass

import version


@dataclass(frozen=True)
class Step:
    title: str
    text: str
    step: str | None = None          # the session step this completes
    points_to: str | None = None     # the window's button or field this is about
    before: bool = False             # to prepare before using the tab


@dataclass(frozen=True)
class TabGuide:
    tab: str                         # the window's key for the tab
    name: str                        # as the tab is labelled, without its number
    steps: tuple


GUIDES = (
    TabGuide("start", "Start", (
        Step("Get the Qualtrics client id and secret",
             "They come from the department's Qualtrics administrator and let this program "
             "act for the department's Qualtrics account. Keep them private. Once they "
             "work, the program can keep them in this computer's secure store (the Mac's "
             "Keychain, or Windows' Credential Manager).", before=True),
        Step("Have ready what the vote needs",
             "The candidates' names as they should appear on the ballot; how many faculty may "
             "vote; the voter list (the Voters tab says how to make it); and a new folder for "
             "this vote's records (empty, or holding only its voter list), somewhere that is "
             "backed up.", before=True),
        Step("Type your name",
             "It goes on every entry in the record as the person running the vote.",
             points_to="operator"),
        Step("Enter the client id and secret",
             "Paste them into their two boxes, unless they are filled in already. The data "
             "centre stays pdx1.",
             points_to="client_id"),
        Step("Check the connection",
             "Click Check the connection. The box at the bottom of the window should say the "
             "credentials are good. The first time, it offers to keep them on this computer.",
             points_to="check"),
        Step("Begin the vote",
             "Click Begin a new vote… and fill in the folder, the vote's name, the candidates "
             "and how many may vote. To carry on with a vote already started, click Open a "
             "vote already under way… instead.", step="create", points_to="new"),
        Step("If a vote cannot go on",
             "If its invitations did not all go out, or its ballot keeps failing its check, "
             "click Abandon this vote… and say why. It deletes the vote from Qualtrics and "
             "clears the window; then begin it again, from scratch. (Abandoning a revote "
             "returns instead to the vote it was for, where a new revote can be started.)",
             step="abandon",
             points_to="abandon"),
    )),
    TabGuide("build", "Build", (
        Step("Create the ballot",
             "Click Create the ballot in Qualtrics. It makes the survey: a Yes/No/Abstain "
             "question for each candidate and a ranking question for each place, each on a "
             "page of its own listing only the candidates not yet ranked, with the security "
             "settings applied.", step="build", points_to="build"),
        Step("Check the ballot",
             "Click Check the ballot. Every line should say ok, and nothing reaches any voter "
             "until it does. If a line fails, wait a minute and check again. If it still "
             "fails, abandon the vote (on the Start tab) and begin it again.",
             step="preflight", points_to="preflight"),
    )),
    TabGuide("voters", "Voters", (
        Step("Prepare the voter list",
             "An Excel workbook (.xlsx) or a CSV file with one row for each faculty member "
             "who may vote, and a column headed Email. Every address must be the voter's "
             "OSU name.# address, such as rivera.1234@osu.edu. Columns for first and last "
             "name are used if they are there. Each voter once, and nobody else. It can be "
             "anywhere: loading it copies it into this vote's folder. An old .xls file must "
             "first be saved as .xlsx. For a short list, no file is needed: the addresses "
             "can be typed in.", before=True),
        Step("Choose the file, or type the addresses",
             "Click Choose the voter list… and pick it. Or click Type the addresses "
             "instead… and enter them one per line; they are saved in this vote's folder.",
             points_to="choose"),
        Step("Look at it first",
             "Click Look at the file first. The box at the bottom says how many voters it "
             "found and names any row it cannot use. The number should be how many may vote.",
             points_to="preview"),
        Step("Load the voters",
             "Click Load them into Qualtrics. If any address is not an OSU name.# address, "
             "the list opens for you to correct it first. Until the ballot opens, a list "
             "can be loaded again to correct it.", step="load_voters", points_to="loadvoters"),
    )),
    TabGuide("run", "Run", (
        Step("Tell the faculty",
             "Agree when the vote opens and closes, and tell the faculty to expect an email "
             "from Qualtrics with their own link to the ballot. Outlook may mark it as from "
             "outside the university.", before=True),
        Step("Open the ballot",
             "Check the invitation's subject and from name, then click Open the ballot. It "
             "is live, but nobody has a link yet.", step="open", points_to="open_ballot"),
        Step("Send the invitations",
             "Click Send the invitations and confirm. Each voter is emailed a link that "
             "works once. This cannot be undone.", step="invite", points_to="invite"),
        Step("Check they were sent",
             "A minute later, click Check they were sent. The ballot can be closed only once "
             "Qualtrics reports every invitation sent. If some never went out, the program "
             "offers to abandon the vote, to begin again.",
             step="confirm_sent", points_to="checksent"),
        Step("Watch the count",
             "Click Refresh the count whenever you like. It shows how many have voted and "
             "whether the quorum is met.", points_to="progress"),
        Step("Close the ballot",
             "At the agreed time, click Close the ballot. Anyone who has not voted can no "
             "longer do so. This cannot be undone.", step="close", points_to="close"),
    )),
    TabGuide("result", "Result", (
        Step("Download the ballots",
             "Click Download the ballots. They are kept read-only, without the times they "
             "were cast, so nothing kept can be matched to a voter.", step="download",
             points_to="download"),
        Step("Look them over, if you like",
             "Look them over reports anything unusual in the ballots, such as an empty one.",
             points_to="checkdata"),
        Step("Count them",
             "Click Count them. The result appears below, by the rule the faculty adopted.",
             step="count", points_to="count"),
        Step("Read the result",
             "Open the written result gives the version to circulate. If it says a revote is "
             "needed, the Revote tab is next; otherwise the Record tab. Below quorum the "
             "ballot decides nothing: seal the record, and hold the vote again.",
             points_to="openreport"),
    )),
    TabGuide("revote", "Revote", (
        Step("Only if the result asks for one",
             "A revote is needed when candidates finish level on all three tests, wherever "
             "in the order they sit. The Result tab says so when it happens. Each level "
             "group has a revote of its own, which asks for the ranking only. Candidates a "
             "revote still leaves level are placed by the chair.", before=True),
        Step("Start the revote",
             "Click Start the revote. It is a new ballot between the level candidates, kept "
             "inside this vote's folder. If two groups are level, their revotes are run one "
             "after the other.", step="revote", points_to="revote"),
        Step("Run it like the first",
             "Go through the Build, Voters, Run, Result and Record tabs again for the revote, "
             "and seal it. The same voter list can be used. The program then returns to the "
             "first vote."),
        Step("Record the chair's decision, if needed",
             "If a revote leaves candidates level, the chair decides their order and explains "
             "the reasons in writing. Click Record the chair's decision, put the candidates "
             "in the chair's order, and enter the chair's name and reasons. Then seal the "
             "first vote on the Record tab.", points_to="chair"),
    )),
    TabGuide("rec", "Record", (
        Step("Seal and verify the record",
             "Click Seal and verify the record, and confirm. It checks the record in this "
             "folder first; only if it verifies does it delete the ballot and the voter list "
             "from Qualtrics. It must then say VERIFIED. If Qualtrics cannot delete them, "
             "nothing is sealed: try again.", step="archive", points_to="archive"),
        Step("Read the audit report",
             "Open the audit report shows every action, who took it and when.",
             points_to="openaudit"),
        Step("Keep the folder",
             "The vote's folder is the evidence. Copy it somewhere that is backed up, as it "
             "is, and change nothing in it.", points_to="openfolder"),
    )),
)

#: The "Begin a new vote" dialog's part.
NEW_VOTE = (
    Step("Folder", "A new folder for this vote (empty, or holding only its voter list), "
                   "somewhere that is backed up. Everything about the vote is kept there."),
    Step("Name", "What the vote is called. Voters see it in the email's subject."),
    Step("Candidates", "One per line, as they should appear on the ballot: up to six. The "
                       "ballot lists them in a random order, set for each vote. With one "
                       "candidate there is no ranking."),
    Step("How many may vote", "The number of eligible faculty; the quorum is worked out from "
                              "it. It should match the voter list."),
)

#: The Quick Guide's last section.
GOOD_TO_KNOW = (
    ("Each tab's tasks are numbered buttons: coral until done, yellow once done. A task "
     "that cannot be taken again is then switched off; the voter list can be corrected "
     "until the ballot opens. When a tab's tasks are complete, the program moves on."),
    ("Everything is written to the vote's folder as it happens. To carry on later, or on "
     "another computer, use Open a vote already under way… on the Start tab."),
    ("If anything goes wrong, the box at the bottom of the window says what, and Copy "
     "copies it."),
    ("In the program, the guide at the top of each tab explains each step, and opens by "
     "itself. Hide the guide hides it; Show the guide, at the bottom of the window, brings "
     "it back."),
)

BY_TAB = {g.tab: g for g in GUIDES}
#: The tab where each session step is taken.
TAB_OF_STEP = {s.step: g.tab for g in GUIDES for s in g.steps if s.step}
TAB_OF_STEP["chair"] = "revote"        # votecontrol.CHAIR: the chair's decision is awaited


# --------------------------------------------------------------- each tab's tasks
#: The buttons a tab needs clicked before its tasks are complete, in order (keys of the
#: window's buttons). Every other button on the tab is optional.
REQUIRED = {"start": ("check", "new"), "build": ("build", "preflight"),
            "voters": ("choose", "loadvoters"),
            "run": ("open_ballot", "invite", "checksent", "close"),
            "result": ("download", "count"), "revote": ("revote",), "rec": ("archive",)}
#: The session step each of those buttons completes.
STEP_OF_BUTTON = {"build": "build", "preflight": "preflight", "loadvoters": "load_voters",
                  "open_ballot": "open", "invite": "invite", "checksent": "confirm_sent",
                  "close": "close",
                  "download": "download", "count": "count", "archive": "archive"}
#: How a task is named in "Still to do", where the button's own words would not do.
TASK_NAME = {"new": "Begin a new vote, or open one already under way",
             "chair": "Record the chair's decision",
             "choose": "Choose the voter list, or type it",
             "checksent": "Check the invitations were sent"}
AFTER = {"start": "build", "build": "voters", "voters": "run", "run": "result"}


#: Where a counted vote stands with candidates left level (votecontrol.VoteRun.tie_stage):
#: None, not counted yet; "none", nothing to revote; "start", a level group needs its
#: revote started; "under_way", a revote is running; "level", this vote is a revote and left
#: its candidates level; "chair", the chair's decision is awaited; "done", every tie decided.
TIE_STAGES = (None, "none", "start", "under_way", "level", "chair", "done")


def button_state(key, vote_open, connected, done, result=None, tie_stage=None,
                 voters_chosen=False, abandoned=False):
    """'todo', 'done' or 'idle' for one of the window's buttons: is its task still to do,
    done, or not a task at present? Optional buttons are always 'idle'. tie_stage: one of
    TIE_STAGES."""
    if key == "check":
        return "done" if connected else "todo"
    if key in ("new", "open"):
        return "done" if vote_open and not abandoned else "todo"
    if key == "choose":
        return "done" if voters_chosen or "load_voters" in done else "todo"
    if key == "revote":
        return {"start": "todo", "under_way": "done", "chair": "done",
                "done": "done"}.get(tie_stage, "idle")
    if key == "chair":
        return "todo" if tie_stage == "chair" else "idle"
    if key == "checksent" and "close" in done:
        return "done"                     # closed (a vote from before the check, or a dry run)
    if key in STEP_OF_BUTTON:
        return "done" if STEP_OF_BUTTON[key] in done else "todo"
    return "idle"


def tab_status(tab, vote_open, connected, done, result=None, tie_stage=None,
               voters_chosen=False, abandoned=False):
    """Where a tab stands, for the strip under its buttons:

    {"state": "todo" | "done" | "idle", "todo": the buttons still to click, "next": the tab
    that follows (None if none), "text": what to say}. A tab is 'done' only when every one
    of its tasks is; 'idle' when there is nothing to do on it at present.
    """
    def out(state, text, todo=(), nxt=None):
        return {"state": state, "todo": list(todo), "next": nxt, "text": text}

    if tab != "start" and not vote_open:
        return out("idle", "Begin or open a vote on the Start tab first.")
    if tab != "start" and abandoned:
        return out("idle", "This vote was abandoned. Begin it again on the Start tab.")
    if tab == "revote":
        if not result or tie_stage is None:
            return out("idle", "Nothing to do here unless the result calls for a revote.")
        if result.get("quorum_met") is False and result.get("ranking_only"):
            return out("done", "This revote did not reach quorum, so it decides nothing. "
                               "Seal its record; the revote is then held again, from the "
                               "first vote.", nxt="rec")
        if result.get("quorum_met") is False:
            return out("done", "This ballot did not reach quorum, so it decides nothing and "
                               "there is no revote. Seal the record; the vote is held again.",
                       nxt="rec")
        if tie_stage == "level":
            return out("done", "Still level after the revote, so the chair decides their "
                               "order. Seal this revote's record; the chair's decision is "
                               "recorded in the first vote.", nxt="rec")
        if tie_stage == "start":
            return out("todo", "Still to do on this tab:", todo=["revote"])
        if tie_stage == "under_way":
            return out("idle", "A revote is under way. It is a vote of its own, in a folder "
                               "inside this one: finish it and seal it.")
        if tie_stage == "chair":
            return out("todo", "Still to do on this tab:", todo=["chair"])
        if tie_stage == "done":
            return out("done", "Every tie has been decided. Seal the record, which writes "
                               "the final ranking.", nxt="rec")
        return out("done", "No revote is needed for this vote.", nxt="rec")
    todo = [k for k in REQUIRED[tab]
            if button_state(k, vote_open, connected, done, result, tie_stage, voters_chosen,
                            abandoned) != "done"]
    if todo:
        return out("todo", "Still to do on this tab:", todo=todo)
    if tab == "rec":
        return out("done", "The vote is finished: its record is sealed, and the vote has "
                           "been deleted from Qualtrics.")
    waiting = tie_stage in ("start", "under_way", "chair")
    nxt = ("revote" if waiting else "rec") if tab == "result" else AFTER[tab]
    return out("done", "Tab tasks complete.", nxt=nxt)


def status(step, done, next_step):
    """'done', 'next' or '' for a step, from the session steps done and the one due next."""
    if step.step is None:
        return ""
    if step.step in done and step.step != next_step:
        return "done"
    return "next" if step.step == next_step else ""


def first_step(guide, done, next_step):
    """Where a tab's guide opens: at its start while nothing on the tab is done (so what to
    prepare comes first); then at the step due next, if it is on this tab; otherwise just
    after the last step done."""
    finished = [i for i, s in enumerate(guide.steps) if s.step and s.step in done]
    if not finished:
        return 0
    for i, s in enumerate(guide.steps):
        if s.step and s.step == next_step:
            return i
    return min(finished[-1] + 1, len(guide.steps) - 1)


def tab_for(next_step):
    """The tab where the next session step is taken (None when nothing is left)."""
    return TAB_OF_STEP.get(next_step)


# ------------------------------------------------------------------- the Quick Guide
def quick_guide_html():
    """The one-page Quick Guide, as a self-contained HTML page (prints on one page)."""
    e = html.escape
    before = [s for g in GUIDES for s in g.steps if s.before and g.tab != "revote"]
    out = [f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{e(version.APP_NAME)} — Quick Guide</title>
<style>
  body {{ font: 10.5pt/1.38 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
         color: #222; max-width: 46em; margin: 1.6em auto; padding: 0 1em; }}
  h1 {{ font-size: 16pt; color: #1f3864; margin: 0 0 .1em; }}
  h2 {{ font-size: 11.5pt; color: #1f3864; margin: 1.1em 0 .3em;
        border-bottom: 1px solid #ccd; padding-bottom: .1em; }}
  .sub {{ color: #666; margin: 0 0 .8em; }}
  ul, ol {{ margin: .2em 0; padding-left: 1.4em; }}
  li {{ margin: .15em 0; }}
  .tab {{ font-weight: 600; color: #1f3864; }}
  .note {{ color: #555; font-size: 9.5pt; margin-top: 1.2em; }}
  @page {{ margin: 1.4cm; }}
  @media print {{ body {{ margin: 0; }} }}
</style></head><body>
<h1>{e(version.APP_NAME)} — Quick Guide</h1>
<p class="sub">Version {e(version.__version__)}. Running a faculty-candidate vote, start to
finish. The program's tabs follow the same order, and only the buttons you may use now are
live.</p>
<h2>Before the day</h2>
<ul>"""]
    for s in before:
        out.append(f"<li><b>{e(s.title)}.</b> {e(s.text)}</li>")
    out.append("</ul>\n<h2>On the day, tab by tab</h2>\n<ol>")
    for n, g in enumerate(GUIDES, start=1):
        steps = [s.title for s in g.steps if not s.before]
        extra = (" <i>(only after a tie: a revote per level group, then the chair)</i>"
                 if g.tab == "revote" else "")
        out.append(f'<li><span class="tab">{e(g.name)}:</span> '
                   f'{e(" · ".join(steps))}.{extra}</li>')
    out.append("</ol>\n<h2>Good to know</h2>\n<ul>")
    for line in GOOD_TO_KNOW:
        out.append(f"<li>{e(line)}</li>")
    out.append(f'</ul>\n<p class="note">{e(version.APP_NAME)} {e(version.__version__)} · '
               f'{e(version.REPOSITORY)}</p>\n</body></html>\n')
    return "\n".join(out)


def quick_guide_words():
    """How many words the Quick Guide's text has (it must fit on one page)."""
    import re
    text = re.sub(r"<style>.*?</style>|<[^>]+>", " ", quick_guide_html(), flags=re.DOTALL)
    return len(html.unescape(text).split())


def write_quick_guide(path):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(quick_guide_html())
    return path


if __name__ == "__main__":
    import sys

    import textout
    textout.utf8()
    if len(sys.argv) > 1:
        print(write_quick_guide(sys.argv[1]))
    else:
        print(f"{quick_guide_words()} words")
