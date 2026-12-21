# UI principles

Read this before adding or changing anything people see. Page Goblin is used mostly on phones, and in December 2026 a day of good features, each landing on its own, left pages crowded with buttons, notices and cards that said the same thing. These rules come from the review that followed (issue #632). They are the bar every UI change has to clear.

## The rules

1. **Every new piece earns its space.** Before adding a button, card, notice or badge, say what it replaces or what it hides behind a tap. *Why:* each addition looks small alone; together they bury the thing people came for. *Example:* the club Overview grew "Personal Ranking" and "Club Statistics" cards (about half a phone screen) that say the same thing every visit; one slim bar with a "Rank your books" button and a "Club stats" link does the job.

2. **Show a thing only to the people it's for.** Gate by role and by situation, not just by permission to see it. *Why:* a control nobody here can use is noise for everyone. *Example:* the RSVP email toggle only matters to people who lead meetings; Join/Create a club cards only help people with no club.

3. **Show the exception, not the normal state.** If almost everyone is in the same state, show nothing; label the outliers. *Why:* a label on every row hides the one that matters. *Example:* member rows show "Bad Standing" to admins, never "Good Standing" on everyone. (Rotation is a deliberate exception, Ethan's call on Dec 19: rows show "In Rotation" and nothing for someone out of rotation.)

4. **Normal states aren't alerts.** Colored alert boxes are for errors and things that need action. Expected rules and status go in one muted line. *Why:* warning boxes for normal things train people to ignore warnings. *Example:* "Admins add the books for this club" as plain text, not an orange "You cannot suggest books" box on every poll.

5. **The main thing comes first on a phone screen.** Decide what a page is for and put it in the first screen (874pt on an iPhone 16 Pro). Banners, tips, forms and secondary sections go below it. *Why:* most people never scroll past the first screen. *Example:* a book page starts with the book and its ratings, not with a private-notes text box; a closed poll starts with the winner.

6. **One place for each control, and say each thing once.** A setting, form or message lives in one spot; other spots link to it. *Why:* duplicates drift apart and double what people scan. *Example:* "Settings" is in the club header, so the Admin tab doesn't repeat a "Club Settings" button; "Ratings are hidden" appears once per page; a poll winner is announced once.

7. **Admin tools live behind a gear or an edit page, not inline.** Members' pages show what members use; admins tap through to edit. *Why:* inline forms and danger zones make every visit look like a settings page. *Example:* a meeting page shows a gear to an edit page, not the whole Edit Meeting form and Delete on every visit.

8. **Lists are compact rows; tap for detail.** A row is the few facts people scan (title, date, result, your mark), and the whole row is the link. No per-row "View" buttons, no labeled field grids. *Why:* tall cards turn 12 items into 6 screens. *Example:* poll history as "Jan 5 · Winner title · You voted", not a card with "Voting Type: Standard" and "Number of Books: 5".

9. **Empty states get one helpful card, not empty sections.** When there's nothing yet, show one card that says what to do next, and hide the sections that would be empty. *Why:* five empty headings look broken and give no next step. *Example:* a new club shows "Set the first book · Start a poll · Invite members", not Action Items, Ranking, Stats and Activity with nothing in them.

10. **Label what you show.** Every icon-only button, badge and number says what it means, in text or an accessible label, and one icon means one thing across the app. *Why:* unlabeled marks read as noise or as bugs. *Example:* the clock icon means "history" in three places with no label; a gear means "reorder clubs" on Home but "club settings" in a club.

11. **Prompts and tips fade once they've done their job.** One-time help (how half stars work, what a promise vote is) stops after the person has used the feature. *Why:* help that never leaves becomes clutter for regulars. *Example:* the half-star tip until someone's first rating.

12. **Calls to action stay buttons; shrink them, don't hide them.** Things members come to do (rank their books, join or start a club, write a note) stay visible as buttons, made compact (a slim bar, a small button) rather than turned into plain text links. Quiet text links are for secondary or reference things, like stats or history. *Why:* decluttering means less space, not less visible; a plain link reads as hidden, and members stop finding features they like. *Example:* "Rank your books" is a filled button with its "N new" count in a slim bar on Overview, with "Club stats" as a link beside it; "Join or start another club" on Home is a small bar with a button, not a text link.

13. **Design for a member in one or two clubs.** Most people are in one or two clubs, not ten. Don't trade a single club's useful detail for space that only matters with many clubs; save compact layouts for long lists. *Why:* a layout tuned for ten clubs strips the detail a one-club member came for. *Example:* Home keeps full club cards (current book, next meeting, View Club) for one or two clubs and only switches to compact cards from three clubs. (Ethan's call, Dec 20.)

## The deliberate exception

**The "Add Page Goblin to your Home Screen" tip stays floating and is pushed hard.** Ethan's call (Dec 19): "i want this to be aggressively pushed on folks". Installing the app is how people get notifications, so this tip is exempt from rules 5 and 11. Don't shrink it, move it inline, or make it one-time without asking him.

## PR checklist for UI changes

- [ ] Checked the change on an iPhone-width screen (402px), top to bottom, as a plain member and as an admin.
- [ ] Each new button, card, notice or badge replaces or hides something, or the PR says why it's worth the space.
- [ ] The page's main thing is still on the first phone screen.
- [ ] Nothing new is shown to people who can't use it, and no label marks the normal state.
- [ ] No alert box for a normal state; no second copy of a control or message that exists elsewhere.
- [ ] New admin controls sit behind a gear or edit page.
- [ ] New lists use compact rows; empty states show one helpful card.
- [ ] Icons and badges are labeled; icons keep their one meaning.
- [ ] Things members come to do are still buttons (compact is fine), not plain text links.
- [ ] Checked the page as a member in one club and in two clubs, not only with the seed data's many clubs.
- [ ] Any UI change not asked for in the issue is listed separately in the PR for a decision, not folded in.
