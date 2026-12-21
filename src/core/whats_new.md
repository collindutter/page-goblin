# What's new in Page Goblin

<!--
Release notes for members, shown on the What's new page (/whats-new/).

How to add a note:
- Add one line under "## Unreleased" for each change a member would notice.
  Skip CI, refactors, migration fixes, admin-only screens and anything behind a feature flag
  that is still off.
- Write it the way you'd text a friend: short, plain, no ticket numbers.
- Put it under a "### Group" heading (Meetings, Voting, Books, Clubs, On your phone...).
  Reuse a group that already exists in Unreleased before adding a new one.

Highlights:
- A release with a big new feature can list a few under "### Highlights", first in the
  release. They show as cards at the top of the page. Keep them to the 1 to 3 best per release.
- Write each as "- [fa-icon-name] Short title: One plain line. {try: key}". The icon is a Font
  Awesome solid icon and is optional. "{try: key}" is optional too and adds a Try it button that
  goes to the feature; the keys are in src/core/whats_new_links.py. The feature still gets its
  normal line in a group below.

`mise run bump:*` turns "## Unreleased" into "## <new version> (<date>)" and starts a new,
empty Unreleased section, so you never write version numbers by hand.
-->

## Unreleased

## 0.39.12 (December 20, 2026)
### Speed
- On a slow connection, icons show and taps work sooner, because they no longer wait on outside servers.
### Stickers
- A sticker you've earned more than once now shows as one tile on your profile with a count, like ×20.
- When a rating earns you a sticker, you'll see a note about it right away.
### Meetings
- Once a meeting proposal stops taking answers, it says so in one quiet line, and admins are pointed straight to picking the time.
- Opening your notes from a past meeting now brings you back to Meeting History, not the club page.
### Voting
- Poll pages are calmer: who can suggest and how many books you've added now show as plain lines, and if you can't suggest a book, the page tells you the real reason, like a book you still need to rate.
- A closed poll's results now fit on your phone, with who suggested each book under its title.
- A suggestion with a note keeps its Edit button next to the title instead of dropping below the note.
- Changing a poll's open and close times now confirms them in plain dates, like "Jan 6, 2027 1:45 AM".
- A poll that an admin closes early now shows the day it really closed.
### Clubs
- The Admin tab is gone: picking the current book and resetting the rotation now live at the top of your club's Settings.
- Recent Activity is shorter: a club's Overview shows the latest 3, and when one person does the same thing several times in a row it shows as one line, like "Sam rated Dune and 2 more". See all still has everything.
- A brand-new club now opens with one welcome card: admins get buttons to set the first book, start a poll and invite members, and members get a note that a book is on the way.
- People now show by their real name across the site, like "Led by Joshua Walker". If someone hasn't added a name, you'll still see their username.
- The bottom of a club's Overview now spells out how the club works: who can vote, who adds books, the rating scale and the bylaws. Leave club moved to the bottom of Members.
- Club settings are shorter: one Save for the name, picture and bylaws, simple dropdowns for who can vote and suggest, and the rating-scale warning only shows when you actually switch scales.
### Wrapped
- Wrapped share pictures now show names and book titles in Arabic, Hebrew, Hindi, Bengali, Thai and other Indian scripts, instead of leaving a blank.
- Very long club names no longer push "Tap or swipe to start" off the first Wrapped screen on small phones.
- Opening a Wrapped link after it closes now shows a friendly note and a way back to your club, not "page not found".
- Wrapped now opens and closes at the same moment for everyone in a club, going by the club's time zone.
### Notifications
- You can now turn off the morning-after reminder to rate where your club met, in Notification Settings.
- Fixed notifications sometimes showing up twice on the same phone.
### Books
- My Ratings is now a tidy list grouped by year, one line per book with your rating, club and date, so you see far more at once.
- Reading History is now part of the Books tab: one list of your club's books with when you read them and "You 3.5 · Club 3.2" ratings. Tap a book to open it, or switch to covers.
- A book's page now always starts with the book, its ratings and your private note. Meetings, the polls it was in and recommendations sit below under More.
### Profiles
- Other members' profiles are shorter: a smaller photo, clubs in common on one line, and a "Show all" button only when you've read lots of books together.
### Clubs
- Recent Activity is shorter: a club's Overview shows the latest 3, and when one person does the same thing several times in a row it shows as one line, like "Sam rated Dune and 2 more". See all still has everything.
- A brand-new club now opens with one welcome card: admins get buttons to set the first book, start a poll and invite members, and members get a note that a book is on the way.
- People now show by their real name across the site, like "Led by Joshua Walker". If someone hasn't added a name, you'll still see their username.
### Books
- A book's page now always starts with the book, its ratings and your private note. Meetings, the polls it was in and recommendations sit below under More.
### Books
- The half-star tip goes away after your first rating, and on the current book card the stars now come first, above the reading progress slider.
### Home
- The number on each club card on Home now says how many things are waiting for you, and if you're in three or more clubs the cards are shorter. The book ranking card shows up once you've rated a book.
### Menu and settings
- Your book clubs now sit at the top of the menu, the menu's button to change their order says Reorder, and Home uses a small up-down arrows button for it.
- Account settings use one short row of links; Third-Party Accounts and MCP Clients are under More.

## 0.39.8 (December 20, 2026)
### Highlights
- [fa-gift] PageGoblin Wrapped: Your club's year in books, from the favorite pick to the toughest critic, with pictures to share. Open until January 20.

### Clubs
- PageGoblin Wrapped is here: tap through your club's 2026 in books, from the books and pages to awards and your own year. Open it from your home screen or your club's Overview until January 20.

## 0.39.5 (December 20, 2026)
### Clubs
- Recent activity on your club's Overview now shows what members are up to, like ratings, stickers and new meetings, with repeats rolled into one line such as "Ana and 3 others rated Dune". Admin changes stay on the full activity page for admins.
### On your phone
- Changing a 10-point rating keeps Save and Cancel side by side instead of dropping Cancel onto its own line.
- The meeting availability grid fits whole days across your phone instead of cutting one off at the edge.
- Poll and meeting deadlines use the same calendar as picking meeting dates, now with a time row, instead of your phone's own date picker.

## 0.39.2 (December 19, 2026)
### Highlights
- [fa-star-half-stroke] Rate in your own words: 5 stars, 10 points, or words like "gotta have it, love it, like it". Your club still sees every rating on its own scale. {try: rating-scale}
- [fa-lightbulb] If you liked this, try that: Recommend a book from anything your club has read, and drop it straight into the next poll. {try: recommend}

### Catching up
- A What's new page (this one!) shows everything that changed since your last visit.

### Book recommendations
- Tell your club "if you liked this, try that": recommend a book from any book the club has read, with a one-line reason.
- Put a recommended book straight into an open poll from the book's page.
- Everything a member has recommended shows on their profile.

### Meetings
- RSVP from a meeting's own page, and see your answer on the home page next to each club.
- Whoever is leading a meeting gets a notification when someone RSVPs.
- See how the whole club rated each meeting place, including on the meeting's own page.
- Get a nudge the morning after a meeting to rate the place, and take a place rating back if you change your mind.

### Voting
- Promise votes are called out at the top of poll results, so nobody has to scroll to find them.
- The "poll closing soon" reminder now reaches members who can vote by promising to finish the book.
- Admins can add the suggestion note when they add a book from the Manage poll page.
- Promised to finish a book? You'll get a reminder to rate it the day after the meeting.
- Promise votes show the day each member rated the book, with late ratings marked.

### Books
- A book's details (who suggested it, its polls and meetings) are open as soon as you land on its page.
- You can tell at a glance which books you've already written notes on.
- Rate books your way: 5 stars, 10 points, or your own words (like "gotta have it, love it, like it"). Your club still sees every rating on its own scale.

### Clubs
- Bylaws can use bold, lists and links.
- Members can read the bylaws on the club's Settings page too.
- Bylaw changes show up in the club's activity feed.
- Admins get a small prompt to write bylaws when the club has none.
- When anyone can suggest books, the suggester page now just says so.

### On your phone
- The install steps and notification settings point at the three dots on iPhone Safari 26.
- Voter names in closed poll results wrap on iPhone instead of running off the screen.

### Tidier screens
- Meeting cards are simpler: RSVP, Add to Calendar and View meeting.
- Meeting History, poll history and past meeting proposals are short lists you can scan, with a Rate link for each meeting place.
- Closed poll results lead with the winner and say it once.
- Everyday poll messages are plain notes instead of warning boxes.
- A book's page shows the club's ratings first, with your private notes below.
- Recommendations have a small Suggest link instead of a big button.
- The club Overview has a Rank your books button and a Club stats link in place of two big cards.
- The Members tab lists members first, with fewer labels on each row.
- Admin tools for meetings sit behind a gear instead of on every meeting page.
- Join and Create a club only take up space if you're not in a club yet.
- Settings is in the menu, and the Notifications page is simpler.

### Using Page Goblin from Claude
- Assistants connected to Page Goblin can now RSVP, read bylaws, write suggestion notes, promise to finish a book, and work with book recommendations and meeting place ratings.

## 0.39.1 (December 19, 2026)

### Highlights
- [fa-calendar-check] RSVP to meetings: Tap Going, Maybe or Can't go, and see who's coming. {try: rsvp}
- [fa-handshake] Vote on a promise: Still reading the current book? Promise to finish it and vote anyway. {try: promise-vote}
- [fa-lock] Private book notes: Jot down what you want to bring up at book club. Only you can see them. {try: notes}

### Meetings
- RSVP to upcoming meetings with Going, Maybe or Can't go, and see who's coming.
- Rate the places past meetings were held, from 1 to 5 stars.

### Voting
- Still reading the current book? You can vote anyway by promising to finish it. Promises are shown to the club.
- Clubs can let members add a short note saying why they suggested a book.
- Untick anyone who should sit this one out before spinning the suggester wheel.

### Books
- Keep private notes on any club book. Only you can ever see them.
- A book's page shows who suggested it, every poll it was in, and its meetings.
- In 5-star clubs, rating on a book's page works like the club page: tap a star to save, tap it again to clear.

### Clubs
- Clubs can write down their bylaws, and members can read them at the bottom of the Overview tab.

### On your phone
- On iPhone Safari, a small tip shows how to add Page Goblin to your Home Screen.

## 0.39.0 (December 19, 2026)

### Books
- Change your rating from the book page with Edit rating, instead of removing it and starting over.

### Voting
- The suggester page explains the difference between random and manual selection.

### Settings
- The email settings page is tidier on phones.

## 0.38.0 (December 19, 2026)

### Highlights
- [fa-award] Stickers: Earn them for being first to rate a book and for club rating streaks. {try: stickers}

### Books
- Joined late or missed the window? Add a late rating to books the club already read. Late ratings get a small *.

### Members
- Earn stickers for being first to rate a book and for club rating streaks of 5, 10 and 25 books.
- Tap any username to open their profile, which shows the clubs and books you share.

### Voting
- Picking suggesters by hand is now one simple checklist.
