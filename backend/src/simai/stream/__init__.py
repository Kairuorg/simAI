"""Account-wide client event stream (Companion protocol v1, docs/companion/protocol.md).

Other modules append short reference events (ids and display fields, never content)
with :func:`simai.stream.service.publish` inside their own transaction. The API streams
them to every client of the owner; ``Last-Event-ID`` resumes after a drop.
"""
