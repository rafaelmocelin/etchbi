"""Reports built in one chat session (ADR 0024).

`persist` writes a view as a Kept Answer and places it, `titles` derives
headlines, `view_run` is the one place a report view's SQL is executed, and
`build` publishes the views a `submit_report` call carried onto the
conversation's report in one transaction, `edit` applies an `edit_report` call
(add, update or remove named views) the same way, `reading` rewrites a view's
Reading for another selection, and `add_to_report` frames the chat request that
asks the model to add an Answer.

Kept free of eager imports: the storage and route layers import `persist`, and
`build` imports them back.
"""
