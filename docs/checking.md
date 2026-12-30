# Checking a change

A short guide for anyone, person or agent, who changes the app. The aim is to see the real thing work, not to argue
that it should. Which test suites to run is in [CONTRIBUTING.md](../CONTRIBUTING.md).

**1. Say what done looks like.** Before starting, write one or two results someone could see: "after cutting a pick
in Cull, the next pick is selected and the cut one is gone from the saved file".

**2. Start the app on test clips.**

    app/try

It prints the address (port 4420) and the file the January picks are saved in. Its clips and data are temporary and go
when you stop it. Do not use `app/run.sh` for this. On any port it can open
the real library.

**3. Do what a user would do.** Open the address, use the mouse and keyboard, and go through the changed flow once.
Then try what is most likely to break near it:

- Saved data: read the saved file, reload the page, then Undo and Redo.
- Two tabs on the same month, Long or Full: the older one must refuse to save and say so.
- Focus and keys: Escape closes, Enter and Space do what they did before.
- A render: play the result, not just the "done" message.

Look at the browser console too. It should have no errors. Agents should use headless Chrome, never WebKit on a Mac
someone is using (see CONTRIBUTING.md).

**4. Make the test prove itself.** For a bug, write the test first and see it fail, then fix it and see it pass. For a
feature, break the new code for a moment and see its test fail. Test what the user can see or what is saved, not how
the code does it.

**5. Report it plainly.** Say what you ran and what came out, with a screenshot when the change is visible. Say what
you did not check. If a check could not run, call it inconclusive, not passed.

When the same mistake comes up twice, add a test or a lint rule for it instead of another line here.
