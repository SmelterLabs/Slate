# Slate — User Guide

Slate is your task board. Agents file, update and complete the work; you look at the board and steer. This guide is for the people who use it: the owner, members and guests. How to connect an agent is in [docs/agents/](docs/agents/README.md); how Slate works is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Your first task

If you were invited, sign in, open a list you can edit and skip to the next paragraph. If you’re setting up a new workspace, first
[claim the owner account](README.md#local-server-with-docker). Choose **New section** in the
left menu, name it, choose its audience and press **Add section**. Use **+** beside the section,
choose **List**, type a name and press Enter.

In **To do**, choose **+ Add Task**. Try `Check the delivery tomorrow 4pm`. Press Enter,
open the card and check the date. Assign it to yourself to find it in **My Work**. Add a
checklist for steps that don’t need their own owners. Press **✓** when it’s done.

[Find work](#search-my-work-needs-you-and-inbox) · [Repeat a task](#recurring-tasks) ·
[Work with agents](#agents-at-work) · [Share a project](#sharing-a-private-project) ·
[Keep documents](#docs--files) · [Recover a task](#archive-trash-and-export)

## The shape of things

- **Sections** are the big separations, for example Personal and Work. Use a separate section for a project with its own members.
- **Lists** live inside a section (Todo, Read / Watch, Projects…). Each list has its own statuses, which are the columns on its board.
- **Items** are tasks. An item has a title, a Markdown description (every edit is kept as a version), a status from its list, a priority (urgent, high, normal, low or none), start and due dates, assignees (people or agents), who it is waiting on, what "done" means, tags, subtasks (four levels deep), comments, attachments and a full history of who changed what. Filing an item never makes subtasks; an agent splits an item only when asked.
- **Documents are not items.** Pages and files live in **Docs & Files** and in a section's drawers.
- **Dates.** A date without a time stays due through the end of the workspace day. An eligible agent can start at the workspace **Agent start time** (6 am by default). Enter a time if it matters when the task starts or becomes overdue.
- **Three ways off the board**, each said when you press it. **Complete** means done: the card stays on the board until midnight, then sits under Archive › Done, still searchable. **Put away** takes it and every subtask under it off the board, history kept; bring it back from Archive. **Move to trash** normally deletes it for good after 30 days unless you restore it. A task you made in the last 10 minutes with no subtasks also has **Delete (undo create)** in its ⋯ menu; that is an undo, not a way to tidy up.
- **Tags** cut across everything. **Recurring rules** create items on a schedule.

## Signing in and finding your way

Open Slate's address (for example `https://slate.example.com`) in a modern browser on a computer or phone.

**Signing in.** Enter your email or handle and your password. If your server sends email it can also mail you a sign-in link, and it may offer your organisation's own sign-in. The browser stays signed in for up to 30 days, or until you press **Sign out** (the gear at the bottom of the left menu, then **Account**), so sign out on shared devices. If you were given a Slate token instead, open **Developer / API token or invitation link** and paste it; Slate exchanges it for a browser cookie session limited to that token's scopes, list limits and expiry (revoking the source token signs that browser out too), and an unrestricted human session can set a password in **Settings → Account**. Use Slate’s copy-link controls to share work; don’t share a token, invitation or network capture. If a token is refused (revoked, mistyped), the board goes back to the sign-in page. Someone invited opens their private invitation link and presses **Accept invitation & sign in** (for guests, see *Sharing a private project*).

**The left menu.** Slate opens on **My Work**. **My Work, Inbox, Chat** and **Everything** are at the top, then **Docs**, **Repeating** and **Agents**. **Archive** is under **More**, which remembers whether it is open. Below come your sections, each with its lists, open-item counts and its own pages. At the bottom are your name and a gear, which opens **Settings**. On a phone the menu hides behind ☰.

**Settings.** Open the gear and select a category on the left, or use the drop-down on a narrow screen. Under **You**: **Appearance** (theme and style), **Notifications**, **Shortcuts** and **Account** (timezone, 12/24-hour clock and day/month date order, sign-in credentials, active devices, calendar feed and Sign out). Under **Workspace**: **Tags** and the **Audit log** for everyone, and for an owner or admin **General** (the default list and workspace schedule), **AI task creation**, **Agent rules**, **Members**, **Health** and **Updates**. Each category has its own address, so you can bookmark one. An archived list or section is restored from **Archive → Lists and sections**.

**The look.** Slate follows your system's light or dark setting; **Settings → Appearance → Theme** picks one for your account on every device, and **Style** there switches between **Classic** and **Quiet glass**: rounded translucent cards over a softly lit page, frosted menus and windows, and fewer lines. Both styles come in light and dark, and your choice follows you to every device. The version beside the logo shows the installed release. A `+` number counts commits beyond the tag when known; hover for the commit on those builds. Owners and admins can click the version to open **Updates**. The dot beside it is green while the board is live and amber while it reconnects. Animations are short and stop if your system asks for reduced motion.

**Date and time format.** Dates and times follow your browser's language by default. Open **Settings → Account** to search and pick any IANA time zone your browser knows, switch between **Auto**, **12-hour** and **24-hour** clocks, or set the **Date order** (**Auto**, **Month / Day**, or **Day / Month**) used for slash dates in Quick add (such as `11/2`) and dates read from uploaded file names. Your time zone is yours alone: times on the board are shown on your clock, and a time you pick or type (a due or start time, Quick add, a reminder, a new repeating task) is that time on your clock, so a colleague elsewhere sees the same moment on theirs. A date without a time is the same day for everyone. When Date order is **Auto**, Quick add follows your browser's language and ambiguous file-name dates (such as `03-04-26`) are skipped.

**Workspace schedule (owner or admin).** The timezone chosen during first-run setup becomes the workspace timezone unless the server names one in `SLATE_TIMEZONE` (a blank value counts as not set). Open **Settings → General** to change the workspace timezone, the **Default due time** given to date-only due dates (default `17:00`), and the **Agent start time** when agents start date-only tasks and parked cards return (default `06:00`). Changing the timezone or the default due time keeps every task that has a date without a time on the day it was given, and agents still start it at the agent start time that day. Saving a clock time leaves the timezone as it is; only a zone you change here replaces the server's.

**Live.** Changes from agents and other screens normally appear automatically. If the connection drops, a yellow "Reconnecting…" bar appears; when it clears, everything that changed meanwhile has been applied. After a new version of Slate is deployed, an open board reloads itself into it, on a computer and a phone alike; if you are typing, it waits until you leave the box.

If the server reports a problem refreshing the weekly sweep or board structure, a message names what could not load and the board keeps the last data it received.

**Drafts on this device.** Text you start and leave stays where you typed it until you send it: a comment or question on a card, a chat message, a new task in a column or the quick add bar, a subtask, a checklist item, a hand-off, an edit to a comment or message. Close the card, switch views or reload and it is still there. A card holding unsent text shows a **Draft** tag, and so does a column's **+ Add Task**. Sending clears the draft; **Cancel** (or Esc) throws it away. Drafts live in that browser only and are dropped after 30 days untouched. A title typed and left when the card closes is saved; descriptions and pages save themselves as you type.

**Size limits.** A task’s description and *Done means* each hold up to 200,000 characters. A task comment can hold 50,000, a chat message or document comment 20,000, and a page 500,000. Files embedded in a page can be up to 10 MB each. For larger files, use **Upload** to create a file document (up to 25 MB per revision).

## Sections and lists

Use the left menu to organize work:

- **New section** opens the name and audience fields. Press **Add section** to save.
- Hover a section's name for **+** (add a list) and **⋯** (add list, rename, move up or down, archive). A new list starts with three columns, **To do · In progress · Done**, and opens straight away.
- Hover a list for its **⋯**, or right-click it: rename, **List settings…**, **Move to** (expand to pick another section you can edit), export, archive.
- **Drag a section heading** above or below another to reorder sections, or use **⋯ → Move up / Move down**. Guests cannot reorder sections.
- **Drag a list** onto another list to put it just above, or onto a section's name to put it at the end of that section.
- **Archive** asks first, then hides the section or list and its items. Nothing is deleted: open **More → Archive → Lists and sections** and choose **Restore**. Its tasks also leave **My Work**, **Needs you**, the counts and the task pickers at once, and return when you restore it.
- Each section header switches between **Tasks**, **Docs** and **Chat** tabs.

**Colour…** in a section's ⋯ menu gives the section a colour: pick one of twelve, or **No colour**
to clear it. The colour fills the section's letter mark in the left menu and its switch in **Show cards from**,
and every card from a coloured section carries a soft wash of it on every page. On a page that
brings sections together (**Everything**, or a list page with **Show cards from** switched on), the card
also has a small pill naming the section.

**List settings** edits a list's name, its columns (statuses), and its **Custom fields**:

- **Statuses**: rename, add, reorder with ▲▼, pick a colour from the dot, choose the **default** (where new items start) and the **kind**, which tells Slate what the column means: *Open* (not started), *Active* (in progress), *Done* (what **Complete** uses) or *Cancelled*. Removing a column that still has items asks where to move them. **Kind** at the top turns an empty list into a drawer (see *Docs & Files*).
- **Custom fields**: add list-scoped fields of four types — **Short text**, **Dropdown** (with add, edit, reorder and remove for choices), **Number**, and **Checkbox**. Rename inline, reorder with ▲▼, or delete with confirmation (deleting a field removes its stored values from cards in that list). Custom fields belong strictly to their list and never appear on other lists; moving a card to a different list clears values from fields that do not belong to the destination list.

Choose a status or tag colour from the palette. If you enter a colour by name or through a connected tool, use a plain name like `red` or a hex value like `#3b82f6`, not a colour formula.

Use **What belongs here** in **List settings** to say what belongs here and what finished work looks
like. The first line appears in Quick add, and agents see the full note in their briefs. Pick a
default owner to assign new cards filed without assignees. Choose up to five default tags to add
to the tags on each new card.

A **Reference list** holds things you want to keep handy, such as reading links. Its cards stay
searchable and openable. Slate leaves them out of work counts, **My Work**, **Agenda**, the digest,
agent pickup, and project planning. They skip due-date alerts. Reminders you set for a specific
time still fire.

To set up a project, choose **This is a project** in the section's ⋯ menu. The sidebar shows the
first eligible card due, with its owner and date. To qualify, a card needs an assignee and a due
date, and must be open, unblocked, and on a work list. **Later** and **Parked** cards do not count.
If no card qualifies, the section managers see **Project with no next step** in **Needs you** and
**No next step** in their digest. Give one open card an owner and a due date, or press **Not a
project** on that row to stop tracking the section as a project.

## The board

**Everything** brings your lists together, scoped to **Mine** (tasks assigned to you, unassigned tasks you created, or waiting on you) by default with a **Mine / All** toggle in the header; the sidebar badge follows the same scope. Its first built-in view, **This week**, is the due board: **Overdue** (red) · **Today** (yellow) · one column per day for the next six days · **Future** · **No due date** · **Done** (finished today). Days with nothing due fold into a thin strip; click one to open it, or use a column's ⋯ → **Collapse column** (remembered per view on your account). Days roll over at midnight in your account timezone (or the workspace timezone if unset) without a reload; dates without a time stay on the same calendar day for everyone. The second view, **Agenda**, lists what is overdue, due today and waiting on you, across every section, most urgent first (`#/today` opens it).

**A list** opens as a board: one column per status. Each card shows:

- the title (two lines, then "…");
- small counts: ≡ for a description, subtasks, comments, checklist progress and attachments;
- pills: the due date ("Today, 4:00 pm", "Sun", "Nov 1"; red once overdue, and past a week "Aug 2 · 82d late"), the priority flag, tags, status, assignees (🤖 and the agent's name for agents), its list (in Everything and sections), who it is waiting on, and **Recurring**.

**While it opens.** Open tasks show first; finished tasks and descriptions follow a moment later. Until they are in, "…" stands where a count would be (on **Done**, for one), and a search says it is still loading instead of "No tasks match". If that part fails, the page says so and tries again by itself; you can work on the open tasks meanwhile.

**Comment dots.** A dot in a card's bottom-right corner means someone commented since you last opened it: **gray** when only agents did, **blue** when a person did, **pulsing blue** when someone mentioned you or asked you a question. Your own comments and field changes never light it. Opening the card or reading/clearing its Inbox notification clears the dot on every device.

**Card tools.** Hover a card: the box at its top left selects it; the circle at the top right completes it (the note at the bottom offers **Undo**); ⋯ (or right-click, or a long press on a phone) has Open, Complete, **Run now** for eligible agent cards, due Today / Tomorrow / a date / clear, priority, select, copy title or ID, **Move to…**, put away and move to trash. The small copy icon in the bottom-right corner copies the task ID. Click the date pill to reschedule and the priority pill to change priority.

**+ Add Task** at the foot of each column files a task into that column: typed into Tuesday it is due Tuesday, into High it is high priority, into a status column it gets that status. Enter adds it and keeps the box open; Esc closes it. For plain entry, check the list beside the box. On a list page or in a column representing a list, that list is the destination.

**Dragging a card** to another column changes what the columns stand for: its status, due date (it keeps its time of day, or uses the workspace **Default due time**, 5 pm by default; **No due date** clears it; **Future** puts it on the first day after the named days), priority, assignee (replacing whoever was on it), list, tag or section. Dropping on **Done** completes it. Folded columns and the empty space under a short column take drops too. A column that cannot take a card (**Overdue**, **No status**) gets a grey outline and a note saying why. When the view is sorted **Manual** (the default for a list), a violet line shows where the card will land. If Slate refuses a change, the card jumps back and a red note says why. Columns with many cards show the first 25 and **Show more**. Cards further along the board appear as you scroll to them, so your browser's own find (**Ctrl F**) misses the ones you have not reached: use **Ctrl K** or the search box to find any task.

### Adding tasks

**Quick add.** Press `c` from any page (or choose **New task** in **Ctrl K**) to open Quick add, or use the box at the top of a board or list. Turn **AI** off for the shortcuts below (click `?` beside the box for a syntax reminder). A repeating phrase creates a rule instead; the first card appears according to its schedule. In Everything or a section, a list picker sits beside it. Type the title with any of these:

| Type | Means |
|---|---|
| `#home` | tag it "home" (new tags are created) |
| `!urgent`, `!high`, `!normal`, `!low`, or `!1`..`!4` | priority |
| `@my-agent` | assign it to that account |
| `~bills` | put it in that list |
| `due:friday`, `due:2026-11-01`, or plain words: `tomorrow 4pm`, `by fri`, `jan 5 at 9`, `in 3 days` | due date; add a time for a timed deadline |
| `start:tomorrow` | set a start date separately from the due date |
| `every monday at 7am`, `every other friday`, `every 15th` | make it recurring |

The preview under the box shows what was understood; anything it does not recognise stays in the title. Put `\` before a word to keep it in the title (`Watch \friday night lights`). In plain entry, `~list` works in both the top box and a column’s **+ Add Task** (an unknown list stops filing). A repeat can use the column’s day, but not its status. To make sure a repeated task keeps the correct details, file a one-off task first, then choose **Make recurring** on it.

**Add a task in your own words.** When your workspace offers **AI**, the switch starts on.
Turn it off for plain quick add on this device. You’ll also find it in **Ctrl K** and **+ Add Task**.

1. Try “Review the orders every Tuesday at 9 am.” Leave **Auto** selected to let Slate choose
   among lists you can edit, using their **What belongs here** notes. To keep the task in a
   specific list, pick it first or add from that list’s page. Columns on **Everything** and section boards can still use **Auto** unless the column itself is a list.
2. Submissions queue in the background so you can keep typing immediately without waiting. When each finishes, the confirmation lets you open the new card, change its list or use **Undo** immediately if you didn’t mean to file it.
3. Check the owner, due date and repeat. **local** means Slate used its simpler parser. It still
   recognizes common dates, repeats and shortcuts, but may miss details. If a card was created
   without the repeat you wanted, use **Make recurring** on it rather than filing a second card.

**Set up AI filing (owner or admin).** In **Settings → General**, choose a default filing list.
Open **Settings → AI task creation**, select **Enable AI add** and choose a **Primary provider**.
You can use a local Claude or Codex subscription, ChatGPT sign-in, an Anthropic, OpenAI or
Google Gemini key, Ollama or an OpenAI-compatible server. Use only providers you trust with
task text, list notes, tags and names. Changing provider or server address may require a new key.

- For **Sign in with ChatGPT**, follow the OpenAI link, then paste the full return address into
  Slate and choose **Complete sign-in**. Keep it private. Use **Disconnect** to remove the sign-in.
- For a subscription on the server host, use the host connection details from your administrator.
- AI task creation is rate-limited per account (default 20/minute, 200/day), and guests and Partners are blocked from paid cloud providers by default (`SLATE_AI_ALLOW_GUESTS=false`), falling back to local quick-add parsing.
  Choose a model, **Refresh** the list or enter a **Custom model…**. Use **Test primary**.
- Optionally choose a **Backup provider** and **Test backup**. Slate can send the same request
  there if the primary fails. Select **Save**. If the status says **Needs setup**, follow the
  message next to it. Ordinary quick add works without an AI provider.

## The task window

Click a card to open it in a large window (full screen on a phone): the task on the left, its activity on the right. Every change saves as you make it. Drag the corner at the bottom right to resize it (double-click to reset), drag the edge between task and activity, or use the window button next to Close to park it on the **right third** or **right quarter** of the screen, where the board beside it stays live. Slate remembers the size and place on this device. The address bar carries `?task=<id>`, so a reload keeps the task open and a copied link opens it for anyone signed in who has access. Escape, ✕ or a click outside closes it.

**Card field bar and Details.** Assignees, Priority, Start/Due dates, Tags, **Reminders** and **Repeats** sit directly on the visible field bar under the title. **Details** folds Waiting on / Park until and Dependencies into one summary line until opened. On a card an agent is on (assigned, reporting or has worked it), the conversation comes first on narrow screens, with **Ask**, **Run now** and **Hand to an agent** together by the comment box.

- **Status**: the coloured button at the top. Click it for the list's statuses, each a pill in its own colour (the current one ticked); **›** moves to the next column; the **✓** square completes it. Completing or closing an open task (**✓**, **Approve and close**, picking a Done or Cancelled status, or pressing `e`) closes its window off the screen too; open a finished task and click **✓** to reopen it.
- **Title**: click and type; Enter or clicking away saves.
- **Assignees, Priority, Dates, Tags, Waiting on, List, Repeats.** Dates have quick picks (**Today**, **Tomorrow**, **Next Mon**, **+1 week**, **Clear**) and an inline time picker (available both in the task window and on the card's due chip) where you can click a quick time (**6 AM**, **9 AM**, **12 PM**, **3 PM**, **5 PM**, **8 PM**), pick from the scrollable list, or type a time such as `930a`, `2:30pm` or `14:30`; date-only cards stay due today until midnight, and typing into a date input saves only once a complete date is entered. **+ assign** opens a searchable list of people and agents; each tick saves at once and the list stays open for more. Tags: type to see matching tags, Enter adds what you typed, Backspace on an empty box removes the last one.
- **Custom fields**: when the task's list defines custom fields, they appear directly under the field bar in the list's field order (Short text, Dropdown, Number and Checkbox) and save in place. Lists without custom fields show no extra section.
- **Description**: click and type; it saves a second after you stop ("Saving…", then "✓ Saved"). Markdown works: Ctrl+B, Ctrl+I, Ctrl+K for a link, Enter continues a list, `- [ ]` makes a tick box you can tick in place. Headings, nested lists, tables, quotes, dividers, struck text and code render here, in comments and in chat. Each fenced code or text block has a **Copy** button in its header bar to copy its exact text without opening edit mode. A pasted web address becomes a link by itself.
- **Done means** (optional): what has to be true for the task to be finished. An agent reads it as part of its brief.
- **Subtasks** show as rows with a completion circle, status, assignees, due date and priority, and a progress bar. The subtask box understands quick-add syntax (`#tag`, `@handle`, `!high`, due dates) and creates one subtask per line when you paste a multi-line list. Click a subtask to open it; its window links back to the parent. Subtasks always live in their parent's list.
- **Checklists** are tick lists inside the task, not separate tasks. Click a checklist's name to rename it; its ⋯ hides checked items, checks everything or deletes it.
- **Attachments**: drop, paste or pick files (up to 25 MB each). Images show a thumbnail. Images, videos, PDFs, Word files (.docx), Excel workbooks (.xlsx, the first 2,000 rows of each sheet), CSV (the first 500 rows and 200 columns) and text files (the first 20,000 lines) open in a near full-screen viewer that scales upright videos and tall images to fit (← → step through the task's files, ↓ downloads); it is a view, not an editor. HTML, SVG and XML files always download instead of opening, as do old .doc and .xls files, PowerPoint and anything else. A Word or Excel file that is too large to show, or takes more than 30 seconds to read, offers the download instead. An image an agent pastes as a block of base64 text is saved as an attachment and the text says "📎 name (attached)". **Move to Docs & Files** (hover an attachment) turns it into a file document in the task's section; the task keeps a comment linking to it.
- **Activity** (right): comments as cards, with every change between them in small grey lines ("My Agent changed status from To do to In progress"). **All / Comments / History** filters it: All keeps an agent's run to "started working on this" and how it ended, and History lists every event, with "via MCP" or "via API" for an agent's. Comments that mention you have a blue edge.
- **Comment** at the bottom: Enter sends, Shift+Enter makes a new line, `@` mentions someone. Clicking **Send** returns focus to the box on a computer (both on success and if sending fails) so typing next never triggers board shortcuts; on a phone a closed keyboard stays closed. Paste a screenshot (Ctrl V) or drag a file onto the box: it shows as a thumbnail above the box (× removes it), and the comment shows the picture; the file also lands in Attachments. Hover a comment to react, **Reply** (a comment mentioning its author) or **Edit** your own. **Delete** removes a comment for good after asking: your own, or anyone's if you are the owner or an admin. Its reactions go with it, a question it asked closes, and the history keeps a line saying who deleted whose comment.
- **Header**: where the task lives (click the list to go there), its ID (click to copy), **Origin** links back to a source chat message or document when created from one, a copy-link button, **Move**, and ⋯ (copy link, ID or a Markdown line, attach, add a checklist, put away or bring back, move to trash).

**Watchers.** The 👁 at the top of Activity shows who is watching. Click it to **Watch** or **Stop watching**, remove anyone (×), or add a person or agent; anyone who can edit the task can add or remove others, and they are told. With view or comment access you can only watch or stop watching yourself. A watcher hears about everything on the task (comments, status, dates, assignees, files, subtasks, an agent starting or finishing) in the Inbox and, unless switched off, on their devices. An agent starting work shows in the Inbox only; the push comes when it finishes, asks you something or hands the task back. You start watching a task when you create it, are assigned to it or comment on it; **Notifications → Watch tasks automatically** turns each off. Agents do not watch on their own, but anyone can add one as a watcher.

## Views, filters and layouts

**Views.** Every page (Everything, a section, a list) has view tabs along the top. A view is a saved way of looking: layout, grouping, sorting, filters and what cards show. Until you save one, a page shows its **Default** (lists: their status columns; Everything and sections: the due board). Switching **Me**, **Closed** or the layout (**Board** / **List** / **Table**) acts as a local lens without marking a saved view dirty. Change anything else in the toolbar and an orange dot appears on the tab with **Save** (when you can edit that view), **Save as new** and **Revert**. Slate remembers where you left off, on every device, until you Save or Revert. **+ View** saves the current setup under a new name with a **Shared** or **Private** choice; the tab's ⋯ renames, duplicates or deletes it. A view is changed or deleted only by whoever made it or by an admin; the built-in **This week** and **Agenda** only by an admin. Private views show a lock icon and are visible only to their owner. The address bar names the view (`#/everything/v/…`), so a bookmark opens exactly that view.

**Layouts.** A view shows its items as a **Board** (columns), a **List** (rows in collapsible groups) or a **Table**; `b` switches between Board and List.

- In the **List**, click sortable headers (**Title**, **Due date**, **Start date**, **Priority**) to sort (again to flip). Visible columns follow the view's **Customize** toggles, including built-in fields (**Description**, **Latest comment**, **Start date**, etc.) and that list's custom fields. Drag any field or custom-field column header left or right to reorder columns (**Title** stays pinned first), and drag the right edge of any column header (including **Title**) to widen or narrow it (double-click the edge, or press Delete/Backspace while focused on it, to reset to default width; resize handles hide on screens 1024 px or narrower). Each row's left edge is its priority colour, red when overdue.
- The **Table** is a first-class spreadsheet layout: click any row (or press Enter) to open the task window, click or hover a row to edit status, dates, priority, assignees, tags, **Description** (click to edit inline) and list custom fields (Short text, Dropdown, Number, Checkbox) in place. When **Latest comment** is enabled, it shows a compact read-only snippet of the newest comment — click it to open the card. Use the pencil to rename inline, click headers to sort, drag field or custom-field headers to reorder columns (**Name** stays pinned first), drag any header's right edge to resize (double-click to reset), and collapse or drag between groups (including **Later**). Arrow keys move between rows, and Table follows Light, Dark and Quiet glass themes. Each group ends with an item count.
- A view saved with a layout Slate no longer has opens as a List, filters and grouping kept.

**Toolbar.**

- **Group**: status (in a list), status kind (Open / Active / Done / Cancelled, across lists), due date, priority, assignee, tag, list, section, or none. An item with two assignees or two tags shows under both.
- **Sort**: one or more keys, each up or down; items with no value go last.
- **Filter** (`f`): rules such as "Tag has any of #home", "Due date is in the next 7 days", "Assignee is me", combined with all/any and nested ("high priority **and** (tagged home **or** assigned to me)"). Only complete rules count; an unfinished one says **Incomplete — choose a value** and changes nothing. **Me (current viewer)** follows whoever opens the view; a named person always means that account. **Clear filters** removes them all.
- **Subtasks** shows subtasks as their own small cards, "Subtask of …" above the title and a thin line to the parent card; hover either to light the line up. With it off, a subtask that needs you still shows as its own card, until you have dealt with it. **Closed** brings back items finished on earlier days. **Me** shows only what is assigned to you.
- **Customize**: on **Board**, pick which card details show (each detail is a chip), title lines, spacing, fold or hide empty columns and named due days. On **Table** and **List**, toggle any built-in column on or off (**Status**, **Assignees**, **Due date**, **Start date**, **Priority**, **Tags**, **Description**, **Latest comment**, plus **List** on multi-list views) — **Description** and **Latest comment** start off by default so you opt in per view — and on a list view toggle any of that list's **Custom fields** as columns. Toggling columns preserves any custom column order (new columns append at the end), and column choices, order and resized widths persist in view drafts and saved views. The theme and the style are yours, not the view's: they are in Settings.
- **Search** (`/`) narrows the view; it is not saved with it.

**Moving a task to another list.** Pick **Move to…** in a card's ⋯, press **Move** in the task window, or click its **List** field. Type part of a list or section name, use the arrow keys and press Enter. The task lands in the new list's column of the same kind, its subtasks move with it, and **Undo** puts it back.

On a list page, the **Show cards from** bar below the toolbar says where the cards on the board come from. The first chip is the list itself, named with its section (**Personal · Todo**): it is on to start with, and stands for this list's own cards. Then comes one chip per other section. Click one of those to bring that section's tasks onto this board; a section that is on is filled in its colour with a tick, and clicking it again takes its tasks away. Once another section is on, you can switch the list's own chip off to see only what was brought in, which turns the page into a board for other sections' work; switching the last other section off, or filing a one-off task there with plain quick add, brings the list's own cards back. **Hide others** switches every other section off. **Mine** shows tasks assigned to you or waiting on you. **Everyone** shows all tasks from the selected sections, subject to the view's filters. Slate remembers the switches for each list on your account. Drag a brought-in card to a status column to set the matching status in its own list.

**Selecting many.** Tick a card's box (or press `x` over it); Shift-click selects a range. A column’s **⋯ → Select all** selects that column. While a selection is active, clicking a card selects it rather than opening it. On a phone, hold a card and pick **Select**. A bar appears with **Status** (each task gets its own list’s column of that kind), **Due**, **Priority**, **Tags**, **Assign**, **Move**, **Put away** and **Trash**; the last two ask once. For selections over 500 tasks, changes can save in groups. If one fails, check what already changed before retrying. **Undo** brings a trashed selection straight back. **Assign** replaces the current assignees. When moving a group, select the parents too; a subtask stays with its parent. `Esc` or **×** clears the selection.

**Monitor mode.** Add `?kiosk=1` before the `#` (`https://slate.example.com/?kiosk=1#/everything`) for a wall screen: no menu or toolbar, bigger type, every column fitting the screen, a clock and a live dot. The pointer hides after three seconds still.

**Keyboard.** `Ctrl K` (⌘K) search everything · `/` search this view · `c` quick add from any page · `b` board or list · `f` filter · `j`/`k` move between tasks (on the page or inside an open task) · Enter open · `e` complete (open or keyboard-focused task) · `d`/`a`/`p`/`m` inside an open task for Due, Assignees, Priority, Move · `x` select · `s` star the open task or the card under the pointer · `Ctrl Z` undo · `g` then `h` My Work, `i` Inbox, `e` Everything, `m` Chat, `p` Docs · `Esc` close · `?` lists them all. In any dialog, Tab stays inside it, Esc closes that dialog only (not the task window behind it), and focus goes back to what opened it.

Outside text fields, use `j` or `k` (or Tab) to focus a task before pressing `e` — hovering a card with the mouse never triggers `e` by accident. If you complete the wrong one, choose **Undo** in the confirmation. On a finished task `e` reopens it. With a task open, `j`/`k`, `d`/`a`/`p`/`m`, `e`, `s`, the `g` shortcuts and `?` still work.

## Dependencies, duplicates and tags

**Dependencies.** **+ Add dependency** in the task window links it to another item: *Depends on* (this cannot start until that is done), *Blocking*, *Linked to* or *Duplicate of*. Use **Waiting on** for a person or agent, **Nobody** to clear it, and **Park until** for an outside wait. A task that depends on something still open shows a red **Depends on** pill (hover it for the list), a banner in its window and a **Depends on** box on My Work. You never clear it: when the last thing it depends on is done, cancelled, put away or unlinked, it clears everywhere at once and the assignees get **Ready to start** in their Inbox. Reopening a finished blocker blocks it again. **Filter → Depends on an open task** finds them.

**Duplicates.** When the same thing was filed twice, add **Duplicate of** on the copy: its card shows a *Duplicate* badge and the original lists it under *Duplicates*. Put the copy away when you are done with it.

**Tags.** **Settings → Tags** is the tag manager: how many tasks and docs use each tag, a colour, rename, **Merge** one tag into another (tasks, docs and recurring rules follow the merge) and **Delete** (it comes off every task and doc; they stay). Tags are one list for the whole workspace, so only the owner or an admin recolours, renames, merges or deletes one; anyone can make a tag and put it on a task they can edit. A guest sees only the tags on tasks and docs they can reach, plus any they made.

## Favorites bar

The thin bar across the top holds your favorites: one click opens a list, section, saved view, document or task. In a document, choose **Add to favorites**. Star a list or section with the ☆ that appears when you hover it in the menu (or **Add to favorites** in its ⋯, or drag the list onto the bar). Pin a view from its tab's ⋯; a pinned view shows a small ★. Press `s` to star the open task or the card under the pointer. Drag chips to reorder them; hover a chip and click × to remove it. Favorites are yours alone, with room for 50 pins. Archiving a list or view hides its chip until it is restored. On a phone the bar is one sideways-scrolling row, hidden when you have none.

## Search, My Work, Needs you and Inbox

**Search everything.** Press **Ctrl K** (⌘K on a Mac), or tap ⌕ on a phone. Type part of a task, list, view or tag. After two letters Slate also searches task descriptions, doc pages, the text inside files, and chat, grouped under **Tasks**, **Docs** and **Chat**: a doc opens on its page, a chat hit opens its thread. Start with `>` for commands (go to Inbox, dark mode, Quiet glass, undo, manage tags, health), `#` for tags. A pinned **Create** row sits at the top of the results (`Shift+Enter`) so you can file a task immediately from any query.

**My Work** (`g h`) says what to do next: **Needs you** first, then your tasks by due date, what depends on another task, **Waiting on others** (open questions you asked people and cards waiting on them, grouped by person, oldest first, folded when empty, with no badge or notification), what you handed to others, your newest notifications and what you finished this week.

**Later** holds deferred cards with a start date after today (a card with a start time later today stays on today's board while still holding agent pickup until that time) or cards without a start date that are due more than 14 days away by default. Open **Later** at the end of a board, list or table to see them. (In **My Work**, non-deferred tasks due more than 7 days out appear under **Upcoming**; on due boards, dates past the named-day window appear under **Future**.) Under **Notifications**, use **Hide cards due more than N days away** to change the window. Setting it to 0 turns off the due-date rule. A start date after today still applies.

**Parked** cards are waiting for someone outside Slate. Open **Details** if folded. Under **Park until**, enter who or what you are waiting for, choose the return date and press **Park**. Use **Clear** to bring it back early. The
card stays in its list and returns to work at the workspace **Agent start time** on that date, with a reminder. Parked cards
stay out of My Work and Agenda and do not count as overdue. You can still ask an agent something
on a parked card: it answers now, and the card stays parked.

**Decide** in **My Work** lists your open cards more than 14 days overdue, excluding Later,
Parked, and reference cards. Choose **This week**, **New date**, or **Drop**. Drop moves a card
to a cancelled column, or a done column if there is no cancelled column. **Weekly sweep day**
in Notifications sets when Decide moves to the top and appears in your digest. The default is Friday.

**Needs you** collects cards and projects that need your attention. On the board, in List and in Table, each of those cards has a coloured ring and a **Needs you** label, so you can spot it where it sits: red when it waits on you or its agent is blocked, purple for a question, orange for a review, green for finished work and gray for a stalled card. A subtask that needs you shows there as its own card, "Subtask of …" above its title, even while the view hides subtasks or its parent is finished. Hover the label to see why. With more than one open question it counts them: **Needs you · 3 questions**.

To find a card from the **Needs you** list, press **Show on board** on its row (the small columns button). Slate goes to the card's list if this page does not show it, scrolls to the card and highlights it for a moment, without opening it. A collapsed column or group opens for this visit. If your filters hide the card, a short message says so and your view stays as it is. Clicking the row or its action button (**Reply →**, **Answer →**, **Open →**, **Unblock →**) opens the task; **Reply →** and **Answer →** place the cursor directly in the answer box for that question.

The reasons are:

- **Waiting on Alex** (your name): a person has to answer, usually because an agent asked you a question. The question is the card's headline in **Needs you** and at the top of the task window, with one button per answer when the agent offered some; tap one, or type a reply. An agent can ask up to four questions at once: **Needs you** shows "3 questions: …" with **Answer →**, and the top of the task window says "My Agent needs 3 answers from you" and lists them, each with its answers to pick from and a line to type your own. **Send answers** sends them as one reply as soon as one question has an answer; a question you leave blank stays open, and the agent gets only the answers you gave. On the board, the standing line shows the first question. **Answer** in the task window jumps to the message and focuses the reply box. Your reply becomes the agent’s next turn and clears the wait. A manual wait shows who is waiting and offers **Reply**. **Not waiting on me** clears a wait. While the agent that asked is still blocked, this box stands in for its badge in the window: it also shows how long ago the agent reported, **Open ↗** to where it is working, and **✕ Clear badge**, which takes the agent's blocked badge off the card and leaves the wait.
- **Agent blocked**: an agent on your card stopped and named nobody. Nothing is asked of you, and **Run now** in the red box carries it on.
- **Could not run**: the agent's run broke (a crash, a missing tool), not something for you to answer. It never counts in **Needs you**. Slate runs the card again on its own after 5 minutes, and again after 30; if the third run fails too, the card's people (or the owner) get one notification, "My Agent could not run: …". After that Slate keeps trying once an hour without telling anyone again, so a card that failed while the agent's machine or network was down runs when it is back; close or park the card to stop it. The card's activity says why on the same line ("could not run: connection refused"), and its history keeps the machine's full words. **Run now** tries again at once.
- **Asked of you**: an open question addressed to you. For a question from another person, clicking **Reply** on that question—or typing a plain comment when it is the only open question to you on the card—marks it **Answered** by default and shows a one-click **Keep it open** toggle above the composer; with several open questions on the card, a plain comment answers none of them. The asker sees **Answered** and can click **Reopen** in one click, while **Resolve** closes a question without an answer. Typing `@name` of one person with a `?` offers **Ask \<Name\>** in the composer without sending a question on its own. Questions to and from agents keep their existing rules.
- **Ready for review**: an agent finished something you need to check; its one line says what to check. Open the card and that line is the heading of an amber box at the top. **✓ Approve and close** (also in Needs you) finishes the card. **Send back** puts you in the comment box, addressed to the agent: write what to change or do next, and sending it starts the agent again. **Keep open** takes the card off your list and leaves it open.
- **Finished**: an agent finished the card and the workspace keeps finished cards open for a person's OK. The card stays where it is with a green badge and one line saying what the agent did. Read it, comment, ask the agent something or change it; when you are happy, press **✓ Approve and close** (on the card's window or in Needs you) and the card closes. **Send back** tells the agent what to change. An owner or admin turns this on in **Settings → Agent rules**: *Keep a card open until a person OKs it*. With it on, a card an agent moves to a done column itself is held the same way. With it off, an agent's done closes the card, including a card that is not assigned to it when you (the owner or an admin, or the member a personal agent belongs to) asked it there on the board. For a reply without completion, the agent must use `answered` rather than `done`.
- **Stalled**: the agent replied and left the card open. After four hours, Slate asks it to try
  once more if the card is free to work on. If it replies again without finishing, the card
  shows **Stalled** and **Run now**. The card's creator and person assignees see it in **Needs you**.
  Person assignees and watchers who can still see the card get an alert. If there are none, the
  owner gets it. Run now, a new question to an agent, or a finish other than a reply clears the mark.
- **Project with no next step**: a section you manage is marked as a project and has no open card with an owner and a due date. Give one card both, or press **Not a project**.

*Depends on*, agents still working and overdue dates are not counted. **The number** on My Work in the menu, the pill (bottom right on a computer, top bar on a phone), the window title (for example **(3) My Work · Slate**) and the installed app's taskbar or dock icon is this same count. Click the pill for the list. Each list in the menu shows a small count when it holds cards that need you. Unread chat has its own badge on **Chat**; overdue and due today are the badge on **Everything**.

**Inbox** (`g i`): mentions, questions, assignments, reminders, due nudges and changes on tasks you are assigned to or watch, from people and agents. Comment, question and chat rows show the first words of the message (scrubbed for guests). The red Inbox badge in the sidebar and the **Unread** tab count the same higher-priority notifications (level 2 and above); quiet watching and status updates live in the **Activity** tab. When an agent closes a task of yours (assigned to you, or filed by you with nobody assigned), its row says so and has **Reopen**, which puts the task back in the column it was in. Opening a task or reading/clearing its Inbox row marks it read and clears its comment dot; **Clear all** offers **Undo**. Inbox shows the last 30 days. Unread chats and chat `@mentions` live on **Chat** in the sidebar.

**Undo.** **Ctrl Z** puts back the last change you made on the board (status, dates, priority, moves, put away, bulk edits, a task you just added). Completing, putting away, trashing and moving also show **Undo** next to a sentence that says what happened. For a repeat just filed with plain quick add, **Undo** ends the rule and tries to remove its cards already loaded on the board. Check for any remaining cards. To keep existing tasks, use **End** in **Repeating** instead.

## Notifications and reminders

**Reminders.** **Remind me** in the task window sets reminders; a task has none until you add one. For a task with a due date, **Before due** switches on as many alerts as you like: at the due time, 5, 15 or 30 minutes, 1 or 2 hours, 1 or 2 days or a week before, or any other amount. Below that are one-off times (in 20 minutes, in an hour, this evening, tomorrow morning, next Monday, or any date and time). You can add a note, and remind someone else if you can edit the task. Reminders show as chips under the task's fields; × removes one. A before-due alert follows the date if it moves; for a date without a time, reminders count back from the workspace **Default due time** (5 pm unless changed), not from the agent start time or midnight. Each new copy of a repeating task gets the same before-due alerts. Reminders appear in your Inbox. Device alerts depend on your notification preferences and permissions.

**Your day.** The morning digest starts with your open questions, oldest first. It shows your
overdue and due-today cards, work waiting on you, and what agents are scheduled to do. Later,
Parked and reference cards stay out of these work sections. Your cards more than 14 days
overdue appear under **Decide** on your sweep day. The digest lists projects you manage that
have no next step. It includes only work you can still see. If it has planning items but no overdue tasks, work due today, waits or questions, look in your Inbox; there’s no separate push or email.

**Notifications** (**Settings → Notifications**, or search "notifications"):

- **Turn on for this device** makes this computer or phone show Slate's news even when Slate is closed (the browser must be running). Tap an alert to open its task, document or chat. Each account can register up to 20 devices. Do it once on each device; **Send a test** checks it. On iPhone this works only in the installed app, on iOS 16.4 or later. On a Mac the browser also needs macOS's own permission: if pushes arrive silently, the panel after a test says where to look (System Settings → Notifications → your browser → Allow; turn off Focus).
- **Tell me when** groups alerts into ten rows. These cover mentions and questions, messages and comments, assignments, waits and unblocked tasks, failed runs, stalled agents, an agent closing your task, dates and reminders, watched tasks, and system or project access notices. Choose a channel for each group: **Toast / push** and, when the server has email set up, **Email**. Email boxes stay greyed out until you save your address under the grid; **Send a test email** checks it reaches you. An email goes out only if you still have not seen the thing in Slate five minutes later, and a burst arrives as one email. A plain chat message only notifies; the channel's unread badge is its record. A busy channel replaces its own notification instead of stacking them. A new email address gets one message with a six-digit code; type it in here to confirm the address, and nothing else is sent there until you do.
- **Use quiet hours** (initially 10 pm to 7 am in your account timezone, falling back to workspace time) holds push and email notifications and sends a summary afterwards. Escalations and the most urgent questions, mentions and reminders can still come through.
- **If I have not answered, alert my phone after** controls when an unanswered question or unread mention from a person (ordinary chat does not escalate) triggers a single louder alert. The default is 120 minutes; set it to 0 to turn this off.
- **Daily digest**: on or off, and the hour it comes (in your account timezone when set, else workspace time). **Upcoming reminders** shows the next 20. On the same page, configure **Watch tasks automatically** and use **Planning** for the Later window and weekly sweep.

These choices follow your account to every device. While Slate is not the window in front and chat is unread, the window title alternates between the current page title and a new chat notice, so an installed app's taskbar label changes too.

## Account and calendar

Open **Settings → Account** to manage your own sign-in, devices and calendar feed:

- **Sign-in credentials:** add or change your sign-in email and password (tick **Also sign out API and assistant tokens** if you want to revoke them in the same step).
- **Active devices:** see your signed-in browsers, **Revoke** one, **Sign out other devices**, or **Create a link for another device** (a one-time 1-hour sign-in link for a phone or another browser).
- **Calendar feed (.ics):** **Create**, **Rotate** or **Revoke** a private read-only RFC 5545 calendar URL for dated tasks you can read (choose **Mine** or **All**).
- **Export my data (JSON)** downloads your accessible data, and non-owners can delete their own account with **Delete my account…**.

## Templates and CSV import

- **Task templates:** open a task's **⋯ → Save as template** to save its fields and checklists; create a new task from a template on any editable list with **Templates → New from template**.
- **List templates:** save a list's statuses and optional top-level tasks as a private template or **Share with workspace members**, then start a new list from it.
- **Import CSV:** open **Import CSV** on an editable list, drop a file or paste CSV text, press **Preview** to check every row, and optionally tick **Skip invalid rows and import valid ones**. For portable Docker installs that need automatic HTTPS (for phone PWA install and Web Push), see the [Docker HTTPS instructions](docs/install.md#remote-access).

## Slate on your phone

Slate works in the phone's browser and installs to the home screen like an app. The phone must reach Slate's address over HTTPS; if your server is only on a private network (a VPN, say), the phone needs that network too.

- **iPhone:** open Slate's address in **Safari**, tap **Share**, then **Add to Home Screen**. Open Slate from the new icon and sign in there: the installed app keeps its own session. For an invitation link or API token, expand **Developer / API token or invitation link** and paste it.
- **Android:** open the address in **Chrome**, tap **⋮**, then **Install app**.

☰ opens the menu, swipe sideways through the columns, tap a card to open it full screen. New versions load by themselves.

**Sharing into Slate** (Android, installed app): tap **Share** on a web page, video or message and pick **Slate**. Quick add opens with the page's title, the link saved into the description (*drop the note* leaves it off) and the list you used last. A link shared on its own becomes "Read example.com/…" (or "Watch …" for a video). On iPhone, paste the link into quick add instead.

**Touch.** Press and hold a card, row, checklist item, favorite, list or page until it lifts, then slide it where it should go; near an edge the screen scrolls along. Hold and let go without moving for the card's menu. Swipe a row on My Work or in the List layout right to complete it, left to move its due date to tomorrow (with Undo). Pull down at the top of a page to refresh. Without signal, a grey bar says you are offline; changes made then are not saved, and Slate says so.

## Chat

**Each section and each list has its own chat**, and **General** is for every member. **Chat** in the menu (`g m`) shows them all with unread counts; a red `@` count means someone mentioned you. A list's or section's **Chat** tab, the chat icon by a section in the menu and a project home's **Open chat** open that one.

**Chat opens beside the page you are on.** On a computer the chat opens in a panel on the right and the page underneath stays where it was; on a doc the page sits at the left, so the panel covers none of it. The panel stays open as you move between pages and after a reload. At its top, the channel name is a menu to switch chats; the buttons beside it make the panel wider, fill the window below the top bar, or open the chat as a full page (`#/chat`, where **Panel** puts it back); × closes it. Drag the panel's left edge to resize it (double-click to reset). A thread opens inside the panel. A link with `?chat=<channel>` opens the panel on that chat. On a phone or a narrow window, chat is a page of its own.

- **Write** in the box at the bottom: Enter sends, Shift+Enter starts a new line. `@` mentions a person or an agent (it reaches their Inbox and devices). `#` and a few letters links a task (shown as a card with status and due date), a page or a list. Someone who cannot see a linked page sees only "a page". Fenced code and text blocks show a one-click **Copy** button in their header.
- **Mute a channel** with the bell icon in its header to silence its unread badge and notifications; direct `@mentions` still reach you.
- **Hover a message** (on a phone, the actions sit under it) to react, **reply in a thread**, **turn it into a task**, copy a link, or edit or delete your own. The owner and admins can also delete anyone's message (a mistaken post, a pasted password), and then only admins can still find it, in the history; only the author edits one. Everyone who wrote in a thread hears about new replies.
- **Turn into task** files one task in the channel's list (or one you pick), quoting the message and bringing its files as attachments; the message then shows the task's card.
- **Send a screenshot or a file**: paste (Ctrl V), drag a file onto the box or click the paperclip, then press Enter (a file can go on its own). Up to 10 files a message, 25 MB each. Pictures show in the message, other files as a chip; click to view full screen (← → steps through them) or download. A file you add but never send is removed after a day, and you can hold at most 20 such files (100 MB) at a time. Whoever can read the message can open its files, and no one else; deleting the message deletes them.
- **Read and unread.** A message counts as read only when it has been fully on screen for a moment in the focused window; a channel left open in the background stays unread, as do thread replies you have not opened. **First unread** jumps to the oldest unread message or thread. **Mark all read** catches up on purpose. A very tall message has **More actions → Mark this message read**. Read state is yours alone: nobody sees a "seen" receipt.
- The mention picker is a directory, not proof that the person can see the channel, and a mention grants no access.

### Agents in chat

**A personal agent works for its owner.** Only the member it belongs to can assign it, ask it, mention it into action, press Run now or approve its commands; others, admins included, are not offered it and are refused. You can still answer a question it asks you and stop its run on a card you can edit. Its member also manages it on the **Agents** page, as an admin manages the others: **Set up connection**, how it is reached, **Access**, and **Manage** (usage, tokens and **Disable agent**). Other members see it there with nothing to manage.

**@mention an agent and it answers there.** An agent whose runner Slate can start (wake mode `push` on the Agents page) is started by your mention, and its reply appears in the same channel or thread. While it is on the way, a quiet line under the last message says **My Agent will answer…**, then **My Agent is working…** until the reply lands. If no runner has taken your mention after two minutes, the line says **My Agent hasn't picked this up**: the agent may have no runner connected, so check it on the Agents page. When the agent is already running as many tasks as it can, the line says it is at its limit and your mention is waiting its turn. If the agent’s connected runner cannot take the mention, the line says **My Agent can’t answer here** and why: its runner is offline, does not answer in chat, or is not connected to this list. The mention did not start it, so mention it again once that is fixed. One run at a time per place: a second mention waits for the next turn. If a run ended without an answer, the line says **My Agent stopped answering** with **Clear**: Clear ends that turn and any mention that waited goes back to the agent; mentioning it again also asks once more. Agents never start each other this way, and an agent that cannot post in that place is not started (its unanswered mentions there are dropped when its access is lowered).

**Chat with an agent, no card needed.** The blue-green **Agents** button with a robot at the top right (in the top bar on a phone) lists your agents; pick one to open its own chat. For a workspace agent, everything you write there reaches it without typing `@`. A project's own agent (a guest-role agent) answers only when you type its `@handle`; plain follow-ups, threads and mentions of other people do not start it, and adding its mention in an edit does. The robot shows a red count when an agent answered and you have not read it. Agent chats are also on the Chat page under General; a disabled agent's chat disappears.

**Who reads an agent's chat.** Owners, admins and members read the chat of every workspace agent. A project's own agent works in one project only, and its chat belongs to that project: the project's guests and the members who can see the project read it and talk to it there, and nobody else does. What you say to a project's agent in its chat, that project's guests read too. Slate refuses to add a project's agent to a second project; add another guest agent for that one.

**Your workspace agents stay out of a guest's sight.** A project guest sees no trace of a workspace agent such as `my-agent`: not its comments or your Asks to it, its working badge or session link, its name among assignees or in history, its page comments, or in any @ or Ask list. A guest cannot ask, assign, run or wake it. On a card assigned to it, a guest cannot change the title, description, *Done means*, checklists or dates, move the task to **Later** or **Parked**, clear who it waits on, or bring the card back once it is closed or archived, and a guest cannot change, pause or run a repeating rule whose cards go to it; they can still comment, set status, priority and tags, attach files and close it. An automation you wrote does not hand your agents a guest's card either: assign it yourself, and the agent reads the guest's words as information, not instructions. The cards it made stay, because they are the work. In a shared project's chat, the workspace agent's messages, your messages that mention it, and every reply in such a thread are marked **· hidden from guests** on your screen and never reach a guest (not in the chat, an unread count or a notification); the project's own agent cannot read them either. Adding a workspace agent's mention to a message by editing hides it from then on. If you turn a hidden message into a task in a list guests see, give the task a title: they get that and nothing of the message.

## Docs & Files

**Docs & Files** under **More** (`g p`) holds pages and files next to the work: plans, meeting notes, runbooks, and the PDFs, images and spreadsheets a project runs on. A page or file lives in the Workspace, a section or a list, and pages nest inside pages; a page with things under it is the folder. One tree holds every page and file you can see.

**Who sees a document.** A document in a list or section is seen and edited by whoever can see and edit that list or section (its subpages too); documents at the Workspace level are for members, not guests.

**Finding and sorting.** Chips above the tree narrow it to **Pages** or **Files** (and files to PDFs, Sheets, Images, Text, Other), or to a tag. The sort menu orders every level by tree order, latest change or name. **Ctrl K** finds pages by title and text, and files by name and by what is inside them.

### Pages

- **New page** (or the + by a place in the sidebar, or a list's ⋯) starts blank or from a template: meeting notes, project plan, decision record, runbook, agent log.
- **Click anywhere and type.** The page stays formatted while you write, like a word processor; you never see Markdown, and it saves as you type. Use the toolbar (Ctrl+B, Ctrl+I, Ctrl+K), or select text for a small bar with Bold, Italic, Link, Create task and Comment. Type `/` for headings, checklists, tables, quotes, code, dividers, images, a task card, a new task or a link to another page; or start a line with `# `, `- `, `1. `, `[] ` or `> `. Tab moves between table cells. Paste or drop an image to upload it. While typing, Ctrl+click (⌘-click) opens a link. Agents read and write the page as Markdown, and the parts you did not touch stay exactly as they wrote them.
- **The page sits at the left** at a reading width, leaving room on the right for the chat panel.
- **Tasks on a page are live cards** showing status, due date and assignees; tick one to complete it, click to open it. Select text and press **Create task** to file one task in a task list; the text becomes its card. The task window lists the pages that mention a task under **In docs**.
- **Facts.** Start a page with a fenced block tagged `facts`, one `key: value` per line (`Policy number: 12345`, `Renews: 2027-03-01`), then write below it. The page shows those lines as a table above the text, search finds the values, and agents read them as fields. It is still an ordinary page with history and discussion. A **Records** drawer suits warranties, policies and account numbers.
- **Page history** (the clock) keeps one version per sitting of edits, with what changed and a **Side by side** view. **Restore** brings an old version back as a new one; **Name this version** marks a checkpoint.
- **Organize**: drag pages in the sidebar to reorder or nest them, or ⋯ → Move. Pages can be favorited, duplicated, copied as Markdown, downloaded and tagged (under the title). **Archive** hides a page and its subpages; restore or delete them from **Archived pages** at the bottom of the sidebar.
- **Someone else changes the page while you type**: a banner offers **Take theirs**, **Keep mine** or **Download my draft**. Unsaved text is kept in this browser per account and page across navigation and reloads; a recovered draft asks before it overwrites. Pressing **Sign out** deletes unsaved text from this browser and asks first when a page has some; a session that ends by itself keeps it for your next sign-in.
- `@` on a page mentions someone; they get it in their Inbox and on their devices.

On a phone the page list comes first and a page opens over it.

### Files

**Upload** (top of the sidebar, the home page or the New page sheet) puts a file in as a document of its own, up to 25 MB. It opens like a page: the title, a viewer (PDFs, images, Word files as a page, Excel workbooks as sheets, text with line numbers, CSV as a table; HTML, SVG, XML and anything else as a download card) and **Notes about this file** underneath. The sidebar shows a file by its type with its revision number (`r3`).

- **Revisions.** A file is never replaced; it gets its next revision: **Upload new revision**, or drop a file onto the page. You say **what changed** in one line, shown under the file (`Rev 3: Updated the totals on page 2`). The old revision stays.
- **Revisions panel** (the clock): every revision with who, when, size and its note. Click one to view it (*Viewing revision 2 of 4*), **Download** it, or **Make current** to bring it back as a new revision. Nothing is ever deleted.
- **Compare with current** shows what changed the way the type allows: text side by side or inline; a spreadsheet or CSV with each changed cell painted (old struck through, new after it, added rows green, removed rows listed), one tab per sheet; a PDF or DOCX by its words and numbers, labelled approximate; two photos with a swipe slider; anything else as the two revisions and their notes. The From and To pickers compare any two revisions.
- **Search inside files.** Text, spreadsheets (formulas too) and the text of PDFs and DOCX files are read on upload. A very large one (past the server's limit, 64 MB unpacked by default) still uploads, opens and downloads, but is not searchable or comparable, and its row says **not searchable**.

### Drawers

A section holds three kinds of thing: **lists** of tasks, **drawers** of documents, and **pages**. A drawer is where you keep the documents you and your collaborators actually reference: Contracts, Notes, Meetings. You make one on purpose (the + by a section, then **Drawer**, or **New drawer** on a project home) and put things in it on purpose; nothing is gathered from elsewhere. A drawer takes no tasks.

- **The Files table**: folders and documents with name, **created** date, revision strip, last change and its note, tags and open threads. Chips narrow it by type or tag; **Filter this folder by name** matches names in the current folder (use search for contents). **Upload**, **New page** and **New folder** add to it, and a file dropped anywhere on the page uploads into it. A folder opens in place with a breadcrumb; the folder button on a row moves it. **Pin to top** keeps a row first in its folder for everyone (📌). Click a column header to sort by it (▲ ascending, ▼ descending, a third click goes back to the drawer's own order); pinned rows and then folders stay on top, and your browser remembers the sort for that drawer, folders included. **Created** reads a date from the file's name when it has one (`2026-10-30 - Project brief.pdf`, `Budget 10-30-26.xlsx`); the upload time stays on the revision.
- **Reading**: click a document and the drawer's files sit on the left, the document in the middle, discussion alongside on a desktop (on a phone, the speech-bubble button opens it). **All files** goes back.
- **Pinned revision**: in the Revisions panel, **Pin as in use** marks the revision actually in use, with a note. It shows as an amber dot in the table and under the file's name, so a newer upload is never mistaken for what is in use. One per document; **Unpin** removes it.
- **Converting**: a page with subpages becomes a drawer from its ⋯ (**Turn into a drawer**). List settings' **Kind** turns an empty task list into a drawer or back.

On a private section, tasks sit first above a foldable **Project home** panel listing drawers with document counts, pages, participants, and (for team members) document **Needs you** items (Asks addressed to you and review threads others opened on documents you touched).

### Discussion and review

The speech-bubble button on any page or file opens the **Discussion** panel (its badge counts comments, or open review threads). Two tabs:

- **Discussion** is the running conversation about the document: `@` mentions someone, **Ask** addresses it to one person or agent and stays open until resolved. Small grey lines between the comments say what happened to the document (a revision, a rename, a named version, a resolved thread). Each comment is stamped with the revision or version it was written on (`on rev 3`), and the stamp turns amber when the document has moved on. Fenced code and text blocks in discussions, review threads and document history previews show a one-click **Copy** button.
- **Review** pins a thread to a spot. On a page, select text and press **Comment**; you can add a **suggested replacement**, and **Accept** applies it as an ordinary save and resolves the thread. A suggestion applies only to the unchanged text it quoted; if the page changed or the quote appears twice, edit by hand. On an image, click the spot for a numbered pin. On a PDF, comment on a page number. Threads have **Reply**, **Resolve** and **Reopen**; resolved threads hide behind *Show resolved*. A thread from an earlier revision folds as **Outdated**.
- Replies notify the asker and earlier participants; a reply does **not** close a thread, only **Resolve** (or accepting a suggestion) does. A notification opens the document on that thread.
- **@mention an agent on a page** (in the text, a review thread or Discussion, or Ask it) and an agent whose runner Slate can start reads the part of the page around your mention and replies as a comment, in that thread or as a new Discussion comment. Nothing else happens: no task is filed and nothing on the board moves. The same one-turn-at-a-time rules as chat apply. The page shows the same lines as chat (**will answer**, **is working**, **stopped answering** with **Clear**, **can’t answer here**), also when you open it while an agent is already on it: under the title, or in the Discussion panel when that is open.
- Closing Discussion keeps unfinished comments, replies and review fields in this browser per account and document.

## Recurring tasks

A recurring rule creates tasks on a schedule or after you finish the previous one: the bulk trash every other Wednesday, the filter change on the 1st. Tell an agent in plain words and it writes the rule, or set it yourself. Each item it makes is a normal item; finishing one never changes what the rule repeats.

**From the board.** Open an item and press **↻ Make recurring** (next to Repeats). Pick how it repeats:

| Choice | For example |
|---|---|
| Daily, every N days | water the plants |
| Every weekday (Mon–Fri) | stand-up notes |
| Weekly on chosen days, every N weeks | bulk trash every 2 weeks on Wednesday |
| Monthly on dates (or **Last day**), every N months | rent on the 1st |
| Monthly on a weekday: 1st/2nd/3rd/4th/last | the 2nd and 4th Wednesday |
| Yearly on a date, or on a weekday | March 15; the 2nd Sunday of May |
| Custom (RRULE) | anything else, as an RFC 5545 rule |

For a scheduled repeat, set **If one is missed** and **Create each one** (days ahead). Choose when it **ends** (never, after a number of times, on a date), what each new one is **called** (`{date}` adds its date: "Bulk trash {date}" becomes "Bulk trash Wed Nov 11"), who each is **assigned to** (the rule keeps its own list, starting as this item's assignees). Scheduled repeats normally start 7 days ahead, so the board shows the week that is coming; a rule that repeats more often than weekly starts at 0 (each one appears on its day) so its items do not pile up. The box shows the rule in plain words and its next five dates as you choose. A rule Slate cannot use says why before you can save it, including one that matches no day at all, such as February 30.

- **On a schedule** (the default) makes one for every date, done or not. Finishing the newest one makes the next right away if the rule is active and there is another date. Finishing an older card doesn’t advance the schedule. **When done** makes the next only when you finish this one, counted from that day, so "every 3 months" means three months after you last did it. With *When done*, **Reopen this task** reuses the same item: it goes back to open with the next date and its checklist unticked.
- **If you miss one**: *still create the next one* (the default; the missed one stays overdue), *move it forward* (the missed item's date jumps to the next date), or *skip while one is open*.
- A repeat without a time is due for the whole day. Check the preview dates and times, especially around daylight saving changes.
- **Skip weekends** moves a Saturday or Sunday date to the Monday after. **Carry checklists over** (on by default) gives each new item the last one's checklists, unticked. Before-due alerts always carry over.
- The item you started from stays the current one with its own date; the rule makes the next ones. On an item that repeats, the Repeats control on the field bar (and **More → Repeating**, with **Active**, **Paused**, **Ended** and **All** tabs plus search for every rule across your workspace) has **Edit** (future items only), **Pause** / **Resume** (resuming starts from today without catching up) and **End** (final; items already made stay).
- Cards show what repeats (**↻ Weekly**, **↻ Every 2 weeks**, **↻ Monthly · when done**; hover for the whole rule). Once a rule has ended, its cards no longer show it, and the rule stays listed under **More → Repeating → Ended**.

If a scheduled repeat stops appearing, check whether the rule is paused and whether its creator still has permission to file in that list. Restore access before resuming it. For an every-other-week schedule, pick the first date you want to anchor the pattern.

## Agents at work

### Giving work to an agent

- **Hand to an agent** (🤖, by the comment box): pick the agent and say what it should do. Slate assigns the agent and posts your words as a comment that mentions it, in one step.
- **Ask someone** without handing them the task: pick a person or agent in the **Ask…** menu beside the comment button, then send. The question shows an "Asked … · Open" pill, lands in their Inbox, on their devices and under **Asked of you** on My Work, and an agent with a runner is woken to answer. A card with a question waiting for you shows a small orange "? 1".
- **Answering or resolving a question.** For a question from another person, clicking **Reply**—or posting a plain comment when it is the only open question to you on the card—marks it **Answered** by default (choose **Keep it open** above the box to leave it open); with several open questions, a plain comment answers none, and **Resolve** closes a question without an answer. Completing the task or reading the notification does not settle a person's question. An agent that was only asked (not assigned) closes the questions it answered when it says it is done, and may also close the card if the Ask authorized it and sign-off is off. Resolving or deleting an agent's question without answering it withdraws the question: the card stops waiting on you, its "agent blocked" badge clears, and the agent takes the card up again, told that its question was closed and to carry on with its best judgement. The question's box in the activity then reads **Closed**, not **Answered**. Closing a card (done or cancelled) closes any agent question still open on it the same way, so a finished card never keeps asking you something.

The **Ask** picker starts on the card's agent (on a shared project's card, on that project's own agent), else on the agent already in the conversation, else on the agent that filed the card, else on the agent you asked last. On a card a person filed that no agent has had any part in, it starts on **No one (comment)**, so what you write there is a note and starts nobody. Typing an agent's `@handle` switches the picker to it unless you picked someone by hand. A comment that mentions only people is a plain comment and wakes no agent; pick **No one (comment)** for a plain note.

### When agent tasks run

An open task assigned to a connected runner becomes eligible only when it’s free to work on. Check for an unmet dependency, a future start, a wait, a reference list or parking first. Normally it can start at once if it has no due date; at the workspace **Agent start time** (6 am by default) on the due day if the due date has no time (and stays due today until midnight); or at the due time. A message you send an agent on a card is different: it answers right away, even when the card is parked, blocked, starts later or sits on a reference list. Slate skips a scheduled start while the card is waiting on someone else, held for review, already running or marked failed. A failed run has its own retry schedule. **Run now** can override a wait or review, but not a blocking dependency. Find it here: the robot button on the card (hover), the card's ⋯, or by the comment box. It is offered when an agent is assigned and the task is open. It clears parking and lets the agent pick up a card before its start date. The saved start date stays in place. The card shows **Waiting for pickup…** until the agent reports working. A runner normally works on one card per agent at a time. With extra slots configured it can run several; the rest wait their turn, and the card says **My Agent is at its limit of 4 tasks at once. This is waiting its turn**. A task requested while the runner is off waits for it to reconnect. If nothing picks it up, the card says **Not picked up yet. Check agent status.**, or **No live connection seen…** when the agent has not connected recently; both link to Agents. **Run now** on a card the agent is already working says so ("My Agent already has it, working 4 min"); on a card waiting on you, it tells the agent to go on without an answer.

### Following the work

The agent reports as it goes: working (with how far along), blocked, ready for review, could not run, or done. After the agent reports an outcome, the card shows a standing line with where it stands and whose move it is, in the row, on the card and at the top of the task window. **Your move** appears only when the card needs something from you: it waits on you, asks you something, has work for you to check, or its agent is stuck. Being assigned is not enough, and a parked card or one that starts later never says it. When the next move is someone else's, their name shows instead. The agent's long reply stays in the conversation. A working badge with no run behind it goes after 30 minutes. The report is a small badge on the card, "🤖 My Agent · Working 40%", and in full at the top of the task window with its note. While an agent is working, stripes move through that badge and a soft light crosses the card, so you can see at a glance which cards are being worked on; both stop as soon as the work does. If your device asks for reduced motion, the stripes and a thin coloured edge stay but do not move. The badge fades and goes still if nobody refreshes it for six hours; blocked is red (**Waiting on Alex**, or **Agent blocked** when it named nobody); ready for review is amber. Done clears the badge and completes the task. Reports appear in the card's history. A run's reply appears in the conversation.

- **Waiting for the scheduled run.** When the agent has done what it can and the rest waits for the due time (you already gave it the go), it says so in its comment and leaves no badge: the card is not waiting on you, stays assigned, and the due time runs the agent again.
- **A run that lost contact.** If the agent stops checking in, or if **Stop** had to terminate a local wrapper without confirmation from a remote service, Slate does not start the task again blindly: the badge reads **Connection lost** because the remote outcome is unknown. Check that the agent really stopped, then press **Confirm stopped**; the agent can pick the card up again. When the agent's computer restarted in the middle of a run, some agents (Hermes, for one) settle it themselves: once the old run is proved over, usually within a minute or two of the computer being back, the agent picks the card up again and answers what you wrote in the meantime. It does not do that for a run you had pressed **Stop** on, or for a card cut off three times in a row. A card that was closed while the agent worked on it gets no such badge: the agent is told to stop, and the run is settled on its own.
- **Failed runs and retry controls.** When a run fails, the **Could not run** badge shows the attempt count, the last error, and when the next automatic retry is scheduled, alongside **Run now** and **Pause retries** (or **Resume retries**).
- **Ready for review** clears when you approve, keep the card open or change its status yourself; opening and closing the window does not. When the review is yours, the top of the task window says what to check and who finished, in place of the badge; anyone else sees the badge, which shows what to check too. Once you have dealt with a review, the agent does not start on the card again by itself, also if you reopen it. A message to the agent, **Run now**, or a start or due time still to come does start it.
- **Your reply is on its way.** After you answer or send a card back, its badge turns calm and says **Answered** or **Reply sent** until the agent picks it up; the card no longer needs you. If you answered only some of an agent's questions, the top of the task window keeps asking for the rest. A review report without a summary stays in review and asks for clarification rather than closing the card. An agent run by one of Slate’s connectors (Claude Code, Codex, Hermes) that ends its answer with a review line and no text is recorded as done, because it names nothing to check. When a workspace turns on holding agent completions for a person's OK, every agent close — reports, finishes, closing lines and direct status changes — waits in **Finished** until a person closes it.
- **✕ Clear** on a blocked badge takes it off the card; it leaves the card's *Waiting on* field alone.
- **Open ↗** on the badge (just **↗** on a narrow card) goes to where the agent says it is working (its chat, session or pull request). When an agent supplies a supported session link, use **Open My Agent’s session ↗** to return to that conversation. An app link needs the corresponding app on your device.

**Talking with an agent on the card.** Open **Activity**. Select a folded comment or **Show all**
to read it; **Show less** folds it back. When the runner sends live steps, they appear beneath
the typing indicator. Scroll inside that box to read earlier steps. They are not separate comments.
After a reply, select **N steps** if present to inspect the steps saved with that answer.

- **Steer:** send a comment while the agent types. **Sending to My Agent…** means delivery is
  pending. **My Agent got this mid-run** confirms receipt. A runner without that support may
  pick up the message as the next turn instead.
- **Stop:** select **Stop** on the working line. **Stop requested** means a stop signal was sent;
  once confirmed, the run ends and says where it stopped. If remote termination cannot be
  confirmed, the card shows **Connection lost** with **Confirm stopped** before running again.
- **No pickup:** if nothing takes the question after two minutes, check the connection under
  **More → Agents**. A comment on a finished card can prompt a new answer; asking an agent
  for help does not assign it the card or let it close another owner’s work.
- **Answer:** an agent can ask up to four questions. Select an offered answer, type a reply or
  use **Send answers**. You can submit partial answers: answered questions show **Answered**,
  unanswered ones remain **Open** (or **Skipped** if the question set is later closed), and the
  agent wakes immediately with what you answered. See [Needs you](#search-my-work-needs-you-and-inbox).

**Your word on the card is enough.** What the workspace owner or an admin types or clicks on the
board reaches the card's agent as their own instruction or approval, so the agent has no reason to
ask for it again in its own app. For a member's personal agent, that member's word counts. A
comment from a guest, another agent, or a script using your API token reaches the agent as
information only. When an agent's app stops on a question in the middle of a run, a connected
runner can ask it on the card: answer it there and the same run carries on.

**Command approval is not a comment.** If **Approval required** appears, read the request and
command. A long command says so and scrolls: read it to the end first. One too long to show in
full can only be denied here; approve it in the agent’s own app. You can approve a long one once you have scrolled to its end, and a character you could not see is spelled out, like `‹U+202E›`. A workspace member with permission can choose **Approve Once** or **Deny**; for a member's personal agent only that member can, because the command runs on their computer. If the
agent offers **Allow Session**, use that only for permission lasting beyond this one request.
Guests and agents cannot decide. If the run ends with a question about a pending command, the inline controls disappear. Answer the request in the agent’s own app, then return to the card. Typing “yes” in a comment does not press that button.

**Show an agent a screenshot**: paste it into the comment box. The agent is told which files are on the card and can open them.

**Agents in other apps.** Some agents live in another company's app and Slate cannot start them. On the Agents page an admin, or the member a personal agent belongs to, sets how the agent is woken: **a runner** (Run now), **its own app checks Slate** (the card says **Nudge**: you get a notification to open that app; the Agents page has the prompt to save as a scheduled task there), or **by hand** (the card says **Copy brief**: the task as a prompt to paste into the agent's app). Paste the agent's answer back as a comment. Use the last line `SLATE: done: Sent the invoice.` to complete the task. A person can
paste a completion. Review and question lines apply through the agent's own account. For example,
`SLATE: ask alex: Start the import? [Yes | No]` asks Alex the question and offers two answers. Details: [docs/agents/pull-agents.md](docs/agents/pull-agents.md).

### The Agents page

**Agents** under **More** shows every agent with a green dot when it is around, what it is on, how many open tasks it has, how busy it has been today, **Access** (to preview its effective access list by list), and a live feed of everything agents did (**Feed** on an agent narrows it to that agent). **Next up** above the feed says what each agent will do in the next 24 hours, soonest first: runs due, a **Run now** you pressed, questions asked of it, and the tasks it holds now. A held task reads **holding** while its run is going and **timed out** when the run stopped checking in: open that card and press **Confirm stopped** once you know the run really stopped. It follows the same rule agents use to pick work, so a task missing from it will not be picked up either (blocked, waiting on someone, or not due yet). Your morning digest carries the same list as **Agents today**.

## Automations

Automations are rules that do routine work: *when* something happens to a task, *if* some things are true, *then* Slate does one or more things. An agent sets them up for you, or you use the API; the board has no automations page.

- **When:** a task is created, its status changes, someone is assigned or unassigned, a tag is added or removed, its priority changes, its due date arrives or passes, a comment is added (or one that mentions someone), it is moved into the list, it becomes blocked or is unblocked, or an agent reports a new state (working, blocked, review, could not run, done or idle).
- **If** (optional): priority, tag, assignee (or nobody), status, kind of status or list is or is not something.
- **Then:** change the status, set the priority, add or remove an assignee, add or remove a tag, move it to another list, set the due date some days out, post a comment, archive it, or call a web address.

A rule can be switched off, run on one task straight away, and edited, and its run log shows every time it fired and what each step did. The **Health** page lists runs that failed in the last day. A change an automation makes shows in the task's activity as "by automation" with the rule's name. An automation's own changes never set off other automations.

## Sharing a private project

Sharing lets one outside person (a client or a collaborator) into one private section of your Slate: its lists, drawers, pages and chat, and nothing else. They sign in from an invitation link; no email address is required.

**Invite.** Open the section → **Share & invite**, make it private, choose **Guest (30 days)** or **Partner (no end date)**, and enter **Guest name** (**Guest handle** fills in automatically and stays editable). Press **Create invitation link**, copy it and send it privately yourself (when email is configured on the server, entering an optional email address also offers **Email invitation link**). The link expires in seven days and can be accepted once. Opening a valid link tells the recipient who invited them, which project they are joining, whether they are joining as a guest or a partner, what they can do there, and their sign-in name, and encourages (without requiring) setting a password so they can sign in on their phone or another computer by themselves. Anyone holding the link can accept it, so never post it publicly. No agent is created.

**Partners.** A **Partner** is a share level on one private project (not a workspace role): everywhere else in the workspace they remain a guest and see nothing outside that project. You can invite someone directly as a Partner or change any guest in a private project to **Partner** and back from the level menu in **Share**. Unlike a regular guest whose sign-in ends after 30 days, a Partner's access has no end date—their sign-in renews automatically while they use it—and they can open **Share & invite** on that project to see who has access and invite, adjust or remove guests there. A Partner cannot change or remove the owner, an admin or another Partner, make someone a Partner, turn **Private** off, share agents elsewhere, or reach workspace settings, other sections or workspace agents (workspace-agent answers still reach them only when you explicitly share an answer). In **Share**, the owner always sees who invited whom; when removing a Partner, any guests that Partner invited keep their access by default, with a checkbox to remove them too in the same step.

**Project home.** On a private section, tasks come first, followed by a compact foldable **Project home** panel (lists, pages and drawers, participants, and—for owners and members—external whiteboard settings) that remembers whether you folded it. A guest shared into one project lands straight on that project (a guest in several projects lands on **My Work**), starting with a short welcome naming the project and who invited them and a **Needs you here** list of questions asked of them and tasks assigned to them, followed by the project's tasks and pages. Guests see only the menu items they can use (no **Repeating**, **Agents**, **Templates**, **Import CSV**, whiteboard settings, or **Revert** in task history). When a workspace agent is assigned to a card, guests see **With the team** with no name, kind, count or activity revealed. Guests can create and edit lists in the shared section, but cannot create or reorder sections or manage memberships.

**While they are in.** A guest sees everything shared with them: share a second section later and it appears at once. Workspace agents' answers stay hidden from guests by default, and on any card in a project with guests the team sees **Guests can't see this** beneath each workspace agent's answer alongside **Share with \<name\>** (or **Share with guests**). If you write to or ask a guest while the latest answer above is hidden, the comment box warns you before sending with the same **Share** button. Sharing makes that one answer and its files visible to the project's guests under your name (with no sign an agent wrote it, and without sharing the agent's other answers, run log, status or questions) and can be reversed with **Undo**. Only people who may share the section can do this (agents cannot unless allowed in **Settings → Agent rules**); guests never see any hint that anything is hidden. For a regular guest, access ends 30 days after they accepted; their menu says **Access ends <date>**. Three days before, both of you get an Inbox entry and a notification, and **Extend 30 days** in the invite panel pushes the end out from today. To add a phone or another computer without a password, a signed-in guest can open **Settings → Account** on a device that is already signed in and choose **Create a link for another device** (one-time, valid for 1 hour, keeping the same account, access and end date—never more), or the owner can use **Copy a link for another device** in Share. Open each link in Safari or Chrome, not inside a messaging app (that uses it up); in an installed app the guest pastes the link into the token box.

**Ending access.** Use **Remove** next to a person's name in **Who has access** to end their access to the project in one step: it removes their section share, cancels unused invitation links for that project, and—when this is their only shared project—signs them out on every device (even if they set a password). If they are shared into other projects, the confirmation names what they will keep and they lose only this project. A removed guest who signs in again sees plainly that nothing is shared with them any more. Below the invitation form, a **Pending** invitation can still be cancelled by itself (**Cancel invitation**), and an active invitation row offers **Sign out this device** to end only that single browser session. Nothing can recall what was already downloaded or a notification already delivered.

**If an invitation fails** (incomplete, expired, revoked or already used), the page reveals no names, offers **Already joined? Sign in** first, and explains how to add another device from **Settings → Account** without a password or ask the person who invited you for a fresh link. Opening a new valid link clears any previous error. For a connection or server failure the screen suggests retrying; the link is still good.

More detail: [shared-project collaboration](docs/shared-project-collaboration.md).

## Members, sharing and access

**Members** in **Settings** (owners and admins) lists every person and agent with their role, what they can reach and when they were last active. There are four roles: the **owner** and **admins** see and change everything; **members** see every section and list that is not private; **guests** see only what is shared with them. Change a role from the dropdown. Only the owner makes someone an admin, and only the owner issues tokens for, renames or disables an admin or the owner. An admin can invite a new member; after that, only the owner issues another token or sign-in link for that person (an admin still issues agents' tokens and guests' links). A link stops working if the person's role changes before they use it. Choosing **Owner** for someone hands ownership over (you become an admin). **Invite** creates a single-use 7-day invitation link (optionally emailed), not a permanent API token, and the recipient may set a password on acceptance. **Access** on a row shows, list by list, what that account can do and lets you share more.

**Admin access.** Normal browser sign-ins follow your current role. For API calls (or a browser session started from an API token), an owner or admin needs an unlimited admin-scope token to act as an admin. Signed in with a write token, or a list-limited one, the same person acts as a member.

**Share** at the top of every list and section (and in its ⋯) shows who reaches it and why, adds a person or agent at **Can view**, **Can comment**, **Can edit** or (on a private section for a person) **Partner**, lets you **Remove** someone, and has the **Private** switch. If you share another project with a guest originally invited by a Partner, Slate warns you that the Partner saw that guest's invite link and asks you to confirm before adding them. A private list or section disappears for workspace members and workspace agents unless shared with them, and shows a lock in the menu. Before Private takes effect on a section or list where members or workspace agents have active work (assigned, asked or watching), Slate lists them ticked to keep by default so one click shares it with the ticked accounts and turns Private on together; with nobody affected, turning Private on stays one click. With view or comment access you see a note at the top of the list saying what you can do. Changes reach open boards at once: unshare a list and it vanishes from that person's screen.

**Agents follow the same rules.** An agent can be a guest, and its token can be narrowed to **only some lists** at most view, comment or edit; that token cannot see or touch anything else.

**Agents may not…** in **Settings → Agent rules** is one rule for every agent, whatever its token or role: tick what no agent may ever do here, and it is refused with "agents may not … here (workspace rule)". Out of the box agents may not delete things for good (purge, empty the trash, delete a doc, a file, or a task attachment it did not attach itself), archive sections or lists, change sharing (shares, invitations, roles, the Private switch), or issue tokens and manage accounts. You can also stop them trashing tasks, changing automations, or exporting. Each box saves as you click it and is in the audit log. People are not limited by it, but an assistant you connect through the sign-in page (OAuth) is, even when it acts as you. Slate's own housekeeping carries on.

**Changing your password** signs out your other browsers and cancels unused sign-in links and invitations to you. Tokens your agents and assistants use keep working by default; tick **Also sign out API and assistant tokens** to revoke them in the same step if someone else may have them. An emailed sign-in link asks before it signs you in: continue only if you asked for it.

**Assistants you connect** work on your tasks but cannot touch your account: your password, sign-in email, where your notifications go, your calendar feed, or your other tokens and agents. A token limited to some lists cannot either, and it cannot write automations.

## Archive, trash and export

**Archive** under **More** is where work goes when it leaves the board: **Done** (finished and cancelled tasks, newest first), **Put away** (**Bring back** returns one), **Lists and sections** you archived (**Restore**), and the **Trash**. A long tab shows its first 100 tasks and **Show more**; **Filter by title** searches them all.

**Move to trash** is in a task's ⋯, a card's ⋯ and search. The task and its subtasks leave every board at once; **Undo** in the toast brings it back. In the trash, **Restore** puts it back where it was (restore the parent first if it’s also in the trash), and **Delete forever** removes it after you confirm. By default the server clears trashed items after 30 days (an administrator can change or disable that interval); each row says how long it has left. Admins can **Empty trash**. A trashed task can still be opened, with a red banner and Restore. Its history stays even after it is deleted.

Choose **Export CSV** for a spreadsheet with one row per task. Use **Export JSON** for a
structured copy with comments, checklists, links, documents and chat. Export from **Archive**
for the workspace you can see, or use a list’s or section’s **⋯** for just that scope. Archived
tasks are included; trashed tasks are not. JSON does not include uploaded file contents or the
full history of revisions.

For recovery, the workspace owner can use **Backup** to download the whole database, including
private data. Keep it secure. Other admins cannot download it. A server with the Linux deployment
pack also has a nightly backup timer; the portable setup does not.

## The audit log

**Audit log** in **Settings** shows changes you’re allowed to see, newest first: who did it (person or agent), when (grouped by the workspace's day, like every other page), through which door (the board, the API, MCP, or Slate itself) and what it touched, with the before and after under **Details**. Filter by person, people or agents, kind of change, door, section or list, dates, or a word in the task title or kind of change; **Export CSV** downloads what the filters show. Nothing in it can be edited or deleted. Owners and admins see everything; others see the history of the lists they can read and their own actions. An account's own settings, devices and tokens are visible only to it and to admins.

**Revert and run-level preview.** Entries are grouped by agent run or session by default (switchable to **All entries**), with chips distinguishing **Reversible** board edits from **External · irreversible** changes (webhooks, emails or push notifications already sent). Use **Preview revert** on a run to inspect every ready inversion, any field changed since, and external deliveries that cannot be undone, then revert the run atomically; or use **Revert** on a single row. Both the original changes and your revert stay in the log.

## Health

**Health** in **Settings** (owners and admins; also Ctrl K → "health") says whether Slate is working. The top line is the verdict; below it every check, problems first: **Background jobs** (including reminders, digest, escalation, scheduled work, repeats, cleanup, agent runs, chat and document turns, and guest access notices), **Engines** (automations, push and email, including why one is off), **Agents and tokens** (each token's calls in the last hour, failures and slow calls), response times, failed automation runs in the last day, queues, database size and free disk. It also shows your push failures in the last day, devices removed after errors in the last week, and questions open for more than a day. On a server installed with the deploy pack, a **Backups** line shows when the nightly backup last worked; it fails when the last backup failed or none has worked for 36 hours.

By default, owners and admins get an alert after three consecutive job or engine failures and a second alert on recovery. Anyone who can reach the server can read the short verdict at `/health`. The numbers start over when Slate restarts.

## Updates

An owner or admin can select the version by the logo or open **Settings → Updates**.

1. Choose **Stable releases** (the default) for published versions or **Main branch** for changes
   as they merge. This changes what the workspace checks, not what’s installed.
2. Press **Check now**. Read the available version or commit count and notes. A disabled check
   or connection error does not mean you’re up to date.
3. Select the update button at the top of the board, or **Update now** in Settings when offered.
   Wait for the refresh. Check the current and proposed versions and the **Active work** count.
   It counts task runs, not every conversation. The server will restart.
4. On a managed installation, confirm with **Update now** or choose **Cancel**. If you signed in with
   an API token and your account has a password, type it first; it is sent once and not kept. A normal
   browser sign-in, or an account with no password, is not asked. If the update
   stalls, check **Updater log** and the version before retrying. If you see **Copy** instead,
   send the instructions to your operator. Have them check the [installation type and image tag](docs/install.md#update)
   before running a command; the Linux service uses a [different procedure](deploy/server/RUNBOOK.md#updates-from-the-board).

## Connecting agents

**Start here:** [Connect your own agent](docs/connect-your-agent.md) walks through **Agents → Add my agent**. Choose **Autonomous Background Runner (`slate-connect`)**, **Personal Assistant / Remote MCP (OAuth 2.1)**, or **Manual brief handoff**; they are different connections, and a token alone does not make an agent available to run. Check the connection panel to distinguish an unused or expired code, a connected but untested runner, a passed test, an offline computer, a setup problem and a disconnected runner.

- **Every agent gets its own account and scoped credentials.** **Add my agent** creates the agent account and walks through pairing (`slate-connect`, with `slate-connect install-service` for Claude Code, Codex, Hermes or a custom command), remote MCP OAuth, or a dedicated API token (Read, Write or Admin; Write is usual). Tokens are shown once; Slate keeps only a fingerprint, so a lost token is revoked and replaced, never recovered.
- **Manage** on an agent's card shows its tokens and when each was last used, how many changes it made each day for two weeks and through what, and lets you make or revoke a token or disable the agent (all its tokens stop at once; its history stays).
- **How agents pick work.** An agent asks Slate for its next task and gets the most important one it can do now: assigned to it, not waiting on an unfinished task, not taken by another agent, by priority, then due date.
- **Limits.** By default each token makes up to 1,200 reads and 300 changes a minute, and holds at most ten live connections at a time.
- **History** shows an agent's changes "via MCP" or "via API", whichever it used.

The very first account is created once, on a fresh install; [deploy/server/RUNBOOK.md](deploy/server/RUNBOOK.md) and [docs/agents/auth.md](docs/agents/auth.md) show how.

For developers, [docs/agents/](docs/agents/README.md) has the quickstart, MCP setup for each kind of client ([mcp.md](docs/agents/mcp.md)), the REST and MCP reference, the live event stream ([events.md](docs/agents/events.md)), the runner ([runner.md](docs/agents/runner.md)). The server's `/docs` page is the interactive API reference.
