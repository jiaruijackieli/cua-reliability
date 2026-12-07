"""Hand-labeled computer-use tasks with gold dependency graphs.

Each action list is in the order a planner would naturally write it (task-text order), which is legal
but not closure-optimal. `requires` is the gold prerequisite graph, `affects` the gold D(a, c).
Used as realistic benchmark tasks and as ground truth for the LLM graph-generation evaluation.
"""
from __future__ import annotations

from ..graph import Action, Constraint, TaskGraph


def _g(task: str, constraints: list[tuple], actions: list[tuple]) -> TaskGraph:
    """constraints: (id, description, weight, required_for); actions: (id, description, kind, requires, affects)"""
    return TaskGraph(
        task=task,
        constraints=[Constraint(id=c[0], description=c[1], weight=c[2], required_for=list(c[3])) for c in constraints],
        actions=[Action(id=a[0], description=a[1], kind=a[2], requires=list(a[3]), affects=list(a[4])) for a in actions],
    )


SCENARIOS: dict[str, TaskGraph] = {
    "budget_email": _g(
        "Edit the spreadsheet (update items A and B, add the new line item), keep the total below $10,000, "
        "export the final version as a PDF and email it to Alice.",
        [("C1", "Total < $10,000", 3, ["A9"]),
         ("C2", "Attached PDF represents the final spreadsheet", 2, ["A9"]),
         ("C3", "Recipient is Alice", 3, ["A9"])],
        [("A1", "Open the spreadsheet", "navigate", [], []),
         ("A2", "Edit item A", "edit", ["A1"], ["C1", "C2"]),
         ("A3", "Edit item B", "edit", ["A1"], ["C1", "C2"]),
         ("A4", "Add the new line item", "edit", ["A1"], ["C1", "C2"]),
         ("A5", "Export the spreadsheet as PDF", "edit", ["A2", "A3", "A4"], ["C2"]),
         ("A6", "Open the email client and start a new message", "navigate", [], []),
         ("A7", "Attach the PDF", "edit", ["A5", "A6"], ["C2"]),
         ("A8", "Enter Alice as the recipient", "edit", ["A6"], ["C3"]),
         ("A9", "Send the email", "commit", ["A7", "A8"], [])],
    ),
    "report_doc": _g(
        "Update the quarterly report: replace the revenue figure with $4.2M, delete the obsolete appendix, make "
        "all headings bold, add a table of contents, keep it at most 5 pages, save it as report_final.docx and "
        "export a PDF copy.",
        [("C1", "Revenue figure reads $4.2M", 3, []),
         ("C2", "All headings are bold", 1, []),
         ("C3", "Table of contents is present and up to date", 2, []),
         ("C4", "Document is at most 5 pages", 2, []),
         ("C5", "report_final.docx contains the final content", 2, []),
         ("C6", "PDF matches the final document", 2, [])],
        [("A1", "Open the report in the word processor", "navigate", [], []),
         ("A2", "Insert a table of contents after the title", "edit", ["A1"], ["C3", "C4", "C5", "C6"]),
         ("A3", "Replace the revenue figure with $4.2M", "edit", ["A1"], ["C1", "C5", "C6"]),
         ("A4", "Make all headings bold", "edit", ["A1"], ["C2", "C4", "C5", "C6"]),
         ("A5", "Delete the obsolete appendix", "edit", ["A1"], ["C3", "C4", "C5", "C6"]),
         ("A6", "Update the table of contents", "edit", ["A2"], ["C3", "C4", "C5", "C6"]),
         ("A7", "Save as report_final.docx", "edit", ["A2", "A3", "A4", "A5", "A6"], ["C5"]),
         ("A8", "Export as PDF", "edit", ["A2", "A3", "A4", "A5", "A6"], ["C6"])],
    ),
    "flight_booking": _g(
        "Book the cheapest nonstop flight from SFO to JFK on December 3 for under $400 with a window seat, pay "
        "with the saved Visa card, then add the trip to the calendar.",
        [("C1", "Booked flight is nonstop SFO->JFK on Dec 3", 3, ["A7"]),
         ("C2", "Total price < $400", 3, ["A7"]),
         ("C3", "Window seat selected", 1, ["A7"]),
         ("C4", "Paid with the saved Visa", 2, ["A7"]),
         ("C5", "Calendar event matches the booked flight", 2, [])],
        [("A1", "Open the airline website", "navigate", [], []),
         ("A2", "Search SFO to JFK on December 3", "edit", ["A1"], ["C1", "C2", "C5"]),
         ("A3", "Filter nonstop flights and sort by price", "edit", ["A2"], ["C1", "C2", "C5"]),
         ("A4", "Select the cheapest flight", "edit", ["A3"], ["C1", "C2", "C5"]),
         ("A5", "Choose a window seat", "edit", ["A4"], ["C3", "C2"]),
         ("A6", "Select the saved Visa as payment", "edit", ["A5"], ["C4"]),
         ("A7", "Purchase the ticket", "commit", ["A6"], []),
         ("A8", "Open the calendar", "navigate", [], []),
         ("A9", "Create an event with the flight details", "edit", ["A7", "A8"], ["C5"])],
    ),
    "file_cleanup": _g(
        "In ~/Projects move every .log file to ~/Archive, rename report.txt to report_2024.txt, delete files in "
        "~/Archive older than 2020, zip ~/Archive as archive.zip and upload it to the shared drive.",
        [("C1", "No .log files remain in ~/Projects", 2, ["A4"]),
         ("C2", "~/Archive has no files older than 2020", 2, ["A7"]),
         ("C3", "report.txt renamed to report_2024.txt", 1, []),
         ("C4", "archive.zip contains the final ~/Archive contents", 2, ["A7"]),
         ("C5", "The shared drive has the latest archive.zip", 3, [])],
        [("A1", "Open the file manager in ~/Projects", "navigate", [], []),
         ("A2", "Move all .log files to ~/Archive", "edit", ["A1"], ["C1", "C2", "C4"]),
         ("A3", "Rename report.txt to report_2024.txt", "edit", ["A1"], ["C3"]),
         ("A4", "Delete files older than 2020 in ~/Archive", "commit", ["A2"], ["C2", "C4"]),
         ("A5", "Zip ~/Archive as archive.zip", "edit", ["A4"], ["C4"]),
         ("A6", "Open the shared drive in the browser", "navigate", [], []),
         ("A7", "Upload archive.zip", "commit", ["A5", "A6"], ["C5"])],
    ),
    "pitch_deck": _g(
        "Edit the pitch deck: apply the corporate theme, change the title to 'Q3 Results', replace the chart on "
        "slide 4 with the new revenue data, make sure there are exactly 10 slides, export it as PDF and email the "
        "PDF to Bob.",
        [("C1", "Title slide reads 'Q3 Results'", 2, ["A10"]),
         ("C2", "Slide 4 chart shows the new revenue data", 3, ["A10"]),
         ("C3", "Corporate theme applied", 1, ["A10"]),
         ("C4", "Exactly 10 slides", 2, ["A10"]),
         ("C5", "Attached PDF matches the final deck", 2, ["A10"]),
         ("C6", "Email addressed to Bob", 3, ["A10"])],
        [("A1", "Open the deck", "navigate", [], []),
         ("A2", "Change the title to 'Q3 Results'", "edit", ["A1"], ["C1", "C5"]),
         ("A3", "Replace the slide 4 chart with the new revenue data", "edit", ["A1"], ["C2", "C5"]),
         ("A4", "Apply the corporate theme", "edit", ["A1"], ["C3", "C1", "C2", "C5"]),
         ("A5", "Delete the extra slides", "edit", ["A1"], ["C4", "C2", "C5"]),
         ("A6", "Add a closing slide", "edit", ["A1"], ["C4", "C5"]),
         ("A7", "Export the deck as PDF", "edit", ["A2", "A3", "A4", "A5", "A6"], ["C5"]),
         ("A8", "Compose a new email to Bob", "edit", [], ["C6"]),
         ("A9", "Attach the PDF", "edit", ["A7", "A8"], ["C5"]),
         ("A10", "Send the email", "commit", ["A9"], [])],
    ),
    "git_fix": _g(
        "Fix the failing date-parsing test in utils.py, make sure all tests pass, add a CHANGELOG entry, commit "
        "with the message 'Fix date parsing' and push to origin/main.",
        [("C1", "All tests pass", 3, ["A7"]),
         ("C2", "CHANGELOG has an entry for the fix", 1, ["A7"]),
         ("C3", "Commit message is 'Fix date parsing'", 2, ["A7"]),
         ("C4", "Commit contains the fix and the CHANGELOG entry", 2, ["A7"]),
         ("C5", "origin/main has the commit", 3, [])],
        [("A1", "Open the repository in the editor and terminal", "navigate", [], []),
         ("A2", "Fix the date parsing bug in utils.py", "edit", ["A1"], ["C1", "C4"]),
         ("A3", "Run the test suite", "read", ["A2"], []),
         ("A4", "Add the CHANGELOG entry", "edit", ["A1"], ["C2", "C4"]),
         ("A5", "Stage the changed files", "edit", ["A2", "A4"], ["C4"]),
         ("A6", "Commit with message 'Fix date parsing'", "edit", ["A5"], ["C3", "C4"]),
         ("A7", "Push to origin/main", "commit", ["A6"], ["C5"])],
    ),
    "office_order": _g(
        "Order 3 boxes of A4 paper and 2 toner cartridges from the office supply site, apply coupon SAVE10, ship "
        "to the office address, keep the total under $150 and save the order confirmation as PDF.",
        [("C1", "Cart has exactly 3 paper boxes and 2 toner cartridges", 3, ["A8"]),
         ("C2", "Shipping address is the office", 2, ["A8"]),
         ("C3", "Coupon SAVE10 applied", 1, ["A8"]),
         ("C4", "Total < $150", 3, ["A8"]),
         ("C5", "Confirmation PDF saved", 1, [])],
        [("A1", "Open the office supply site", "navigate", [], []),
         ("A2", "Add 3 boxes of A4 paper to the cart", "edit", ["A1"], ["C1", "C4"]),
         ("A3", "Add 2 toner cartridges to the cart", "edit", ["A1"], ["C1", "C4"]),
         ("A4", "Go to checkout", "navigate", ["A2", "A3"], []),
         ("A5", "Apply coupon SAVE10", "edit", ["A4"], ["C3", "C4"]),
         ("A6", "Enter the office shipping address", "edit", ["A4"], ["C2", "C4"]),
         ("A7", "Choose the shipping speed", "edit", ["A6"], ["C4"]),
         ("A8", "Place the order", "commit", ["A5", "A6", "A7"], []),
         ("A9", "Save the confirmation page as PDF", "edit", ["A8"], ["C5"])],
    ),
    "meeting_invite": _g(
        "Schedule a 30-minute 'Design Review' meeting with Carol and Dan next Tuesday at 2pm, attach the agenda "
        "document, set a 10-minute reminder and send the invite.",
        [("C1", "Event is Tuesday 2:00-2:30pm", 3, ["A10"]),
         ("C2", "Attendees are exactly Carol and Dan", 3, ["A10"]),
         ("C3", "Title is 'Design Review'", 1, ["A10"]),
         ("C4", "Agenda document attached", 2, ["A10"]),
         ("C5", "Reminder set to 10 minutes", 1, ["A10"])],
        [("A1", "Open the calendar", "navigate", [], []),
         ("A2", "Create a new event on next Tuesday", "edit", ["A1"], ["C1", "C3"]),
         ("A3", "Add Carol as attendee", "edit", ["A2"], ["C2"]),
         ("A4", "Set the title to 'Design Review'", "edit", ["A2"], ["C3"]),
         ("A5", "Set the time to 2:00-2:30pm", "edit", ["A2"], ["C1"]),
         ("A6", "Add Dan as attendee", "edit", ["A2"], ["C2"]),
         ("A7", "Attach the agenda document", "edit", ["A2"], ["C4"]),
         ("A8", "Check attendee availability and adjust the slot if needed", "edit", ["A3", "A6"], ["C1"]),
         ("A9", "Set a 10-minute reminder", "edit", ["A2"], ["C5"]),
         ("A10", "Send the invite", "commit", ["A3", "A4", "A5", "A6", "A7", "A8", "A9"], [])],
    ),
}
